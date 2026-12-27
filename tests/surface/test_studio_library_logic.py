"""Studio 도서관의 순수 모듈(D769) - 이름에서 id 짓기 · 툴의 글 · MCP 서버의 명령과 상태 · 평가와 번들이 읽히는 글 · 숨은 글자 드러내기를 node 로 불러 표로 잰다.

`frontend/src` 의 `features/studio/library.js` · `lib/freeId.js` · `lib/evalRules.js` · `lib/bundleMembers.js` · `lib/hiddenText.js` · `lib/format.js`(spokenName) 이고, 화면의
점검이 서버의 문(`studio_tools` · `skill_store` · `eval_store` · `repository_bundle_store` · `mcp.registry`)과 같은 답을 내는지는 그 함수를 직접 불러 맞댄다. 화면만 통과시키면 사람은
저장을 누른 뒤에야 막히고, 화면만 막으면 될 일이 안 된다. 이 화면들을 실제로 눌러 보는 것은 frontend/tests/studio-library.spec.js 의 몫이다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _optional import needs
from _paths import REPO_ROOT
from backend import eval_store, repository_bundle_store, safepath, skill_store, studio_tools

SRC = REPO_ROOT / "frontend" / "src"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [src, callsPath] = process.argv.slice(2)
const load = (name) => import(pathToFileURL(`${src}/${name}`).href)
const mods = {
  library: await load('features/studio/library.js'), freeId: await load('lib/freeId.js'), rules: await load('lib/evalRules.js'),
  bundle: await load('lib/bundleMembers.js'), hidden: await load('lib/hiddenText.js'), format: await load('lib/format.js'),
}
process.stdout.write(JSON.stringify(JSON.parse(readFileSync(callsPath, 'utf8')).map(([module, name, args]) => {
  const target = mods[module][name]
  return (typeof target === 'function' ? target(...args) : target) ?? null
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
        proc = subprocess.run([node, str(tmp_path / "runner.mjs"), str(SRC).replace("\\", "/"), str(tmp_path / "calls.json")],
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert proc.returncode == 0, proc.stderr[-2000:]
        return json.loads(proc.stdout)
    return run


# ── 코드로 만든 툴(D805) ────────────────────────────────────────────────
CODE_TOOL = {"operation": "script", "parameters": ["srt", "fps", "unit", "strict"], "inputs": [
    {"name": "srt", "kind": "file", "required": True, "about": "the subtitle file"}, {"name": "fps", "kind": "number", "required": True, "about": "frames per second"},
    {"name": "unit", "kind": "string", "required": False, "about": "what it counts in", "choices": ["8.8", "10.9"]}, {"name": "strict", "kind": "boolean", "required": False, "about": "refuse gaps"}]}


def test_a_code_tool_is_tried_with_only_what_was_filled_in(js):
    """비운 칸을 빈 글로 보내면 함수의 기본값이 서지 않는다. 글 툴은 여전히 모든 자리를 보낸다."""
    plain = {"operation": "template", "parameters": ["topic", "place"]}
    sent, given, fields, *choices = js(
        ("library", "argumentsOf", CODE_TOOL, {"srt": "1\n", "fps": "25", "unit": ""}), ("library", "argumentsOf", plain, {"topic": "Rain"}), ("library", "fieldsOf", plain),
        *[("library", "choicesOf", item) for item in CODE_TOOL["inputs"]])
    assert sent == {"srt": "1\n", "fps": "25"} and given == {"topic": "Rain", "place": ""}
    assert [field["name"] for field in fields] == ["topic", "place"]
    assert choices[:2] == [None, None] and [[one["value"], one["label"]] for one in choices[2]] == [["8.8", "8.8"], ["10.9", "10.9"]]
    assert [one["value"] for one in choices[3]] == ["true", "false"]


def test_a_test_of_a_code_tool_reads_as_what_goes_in_and_what_comes_out(js):
    lines = js(("library", "testLine", {"about": "a", "arguments": {"a": 1, "b": "x"}, "expect": {"sum": 2}}), ("library", "testLine", {"about": "a", "arguments": {}, "contains": "ok"}),
               ("library", "testLine", {"about": "a", "arguments": {"a": 0}, "error": "zero"}), ("library", "testLine", {"about": "a", "arguments": {"a": "y" * 200}, "expect": 0}))
    assert lines[:3] == ['a: 1, b: "x" → {"sum":2}', ' → has "ok"', 'a: 0 → refuses with "zero"']
    assert lines[3].endswith("… → 0") and len(lines[3]) < 100


def test_edited_tests_go_back_as_they_were_read(js):
    tests = [{"about": "1 and 1 make 2", "arguments": {"a": 1}, "expect": 2, "tolerance": 0.1}]
    [text] = js(("library", "testsText", tests))
    back, broken, wrong = js(("library", "testsOf", text), ("library", "testsOf", "[1, 2"), ("library", "testsOf", "{}"))
    assert back == tests and broken is None and wrong is None
    fine, empty, long, unread = js(*[("library", "toolProblems", {"name": "a", "description": "b", "operation": "script", "expression": code, "tests": tests_text})
                                     for code, tests_text in (("def run(): ...", text), (" ", text), ("a" * 12_001, text), ("def run(): ...", "["))])
    assert fine == {} and list(empty) == ["expression"] and "12,000" in long["expression"] and list(unread) == ["tests"]


# ── 이름에서 짓는 id ────────────────────────────────────────────────────
NAMES = ["Email draft", "  Email   draft  ", "코드 리뷰", "", "🙂🙂", "***", "Ünïcode Café", "9 lives", "_x_", "-lead-", "CON", "nul", "Com1", "LPT9", "a" * 57, "a" * 58, "a" * 59,
         "a" * 200, "x-" * 60, "Release (v2.0)!", "tool/server:v2"]
# 종류 → (선택 칸, 서버가 그 id 를 받는가)
KINDS = {
    "tool": ({"fallback": "tool"}, lambda i: bool(re.fullmatch(studio_tools._TOOL_ID, i))),
    "skill": ({"fallback": "skill"}, lambda i: bool(skill_store.NAME_RE.fullmatch(i))),
    "eval": ({"fallback": "eval"}, lambda i: bool(eval_store._ID.fullmatch(i))),
    "bundle": ({"fallback": "bundle", "join": "-"}, lambda i: bool(repository_bundle_store._NAME.fullmatch(i)) and len(i) <= 64),
}


@pytest.mark.parametrize("kind", KINDS)
def test_every_name_gives_an_id_the_server_takes(js, kind):
    """이름이 무엇이든(한글 · 이모지 · 빈 이름 · 아주 긴 이름 · Windows 의 장치 이름) 서버가 받는 id 가 나오고, 같은 이름을 거듭 써도 겹치지 않는다."""
    options, takes = KINDS[kind]
    taken = {name: [] for name in NAMES}
    for _ in range(4):
        ids = js(*[("freeId", "freeId", name, taken[name], options) for name in NAMES])
        for name, ident in zip(NAMES, ids):
            assert takes(ident) and not safepath.reserved_device_name(ident), (name, ident)
            assert ident not in taken[name], (name, ident)
            taken[name].append(ident)


def test_a_windows_device_name_is_never_an_id(js):
    """그 이름의 파일은 Windows 에서 만들 수 없어 서버가 거절한다 - 서버의 표에 든 이름을 하나하나 넣어 본다."""
    names = sorted(name for name in safepath._WIN_DEVICE_NAMES if re.fullmatch("[a-z0-9]+", name))
    assert len(names) >= 22
    ids = js(*[("freeId", "freeId", name, [], {"fallback": "tool"}) for name in names])
    assert [name for name, ident in zip(names, ids) if safepath.reserved_device_name(ident)] == []


def test_ids_read_like_the_name_and_count_up(js):
    ids = js(
        ("freeId", "freeId", "Email draft", [], {"fallback": "tool"}),
        ("freeId", "freeId", "Email draft", ["email_draft", "email_draft_2"], {"fallback": "tool"}),
        ("freeId", "freeId", "Release (v2.0)!", [], {"fallback": "bundle", "join": "-"}),
        ("freeId", "freeId", "코드 리뷰", ["skill"], {"fallback": "skill"}),
        ("freeId", "freeId", "con", [], {"fallback": "tool"}),
        ("freeId", "freeId", "A very long name that goes on", [], {"fallback": "agent", "join": "-", "max": 12}),
        ("library", "toolIdOf", "Email draft", ["email_draft"]), ("library", "toolIdOf", "툴"))
    assert ids == ["email_draft", "email_draft_3", "release-v2-0", "skill_2", "con_tool", "a-very-long", "email_draft_2", "tool"]


# ── 툴의 글 ───────────────────────────────────────────────────────────
TEXTS = {
    # 글 → 서버가 새 툴로 받는가(`studio_tools._parameters`)와 같은 답이 나와야 한다
    "one-input": "Hello {{name}}", "two-inputs": "{{a}}{{b}} and {{a}}", "no-input": "A fixed line", "single-braces": "a } b { c {x}", "json-shape": '{"user": "{{user}}"}',
    "underscore-digits": "{{topic_2}}", "longest-name": "{{" + "a" * 64 + "}}", "many-lines": "# {{title}}\n\n{{body}}\n", "most-inputs": " ".join("{{a%d}}" % n for n in range(32)),
    "empty": "", "blank": " \n ", "nameless": "{{}}", "spaced": "{{ name }}", "open": "{{name", "closed": "name}}", "digit-first": "{{1st}}", "korean-name": "{{이름}}",
    "dashed-name": "{{first-name}}", "name-too-long": "{{" + "a" * 65 + "}}", "too-many-inputs": " ".join("{{a%d}}" % n for n in range(33)), "nested": "{{a{{b}}}}",
}
LOCAL = {"id": "x", "name": "Tag", "description": "Make a tag", "icon": "wrench", "operation": "template", "expression": "{{a}}", "serverId": None, "toolName": None}


def server_takes(fields: dict) -> bool:
    try:
        made = studio_tools.ToolCreate.model_validate(fields)
        studio_tools._parameters(made.operation, made.expression)
        return bool(made.name.strip() and made.description.strip())
    except ValueError:                                                                     # pydantic 의 거절과 SkillError 둘 다다
        return False


def draft(**change) -> dict:
    return {**LOCAL, "serverId": "", "toolName": "", **change}


@pytest.mark.parametrize("case", TEXTS)
def test_the_editor_and_the_server_agree_on_a_template(js, case):
    text = TEXTS[case]
    [problems, inputs] = js(("library", "toolProblems", draft(expression=text)), ("library", "inputsOf", text))
    takes = server_takes({**LOCAL, "expression": text})
    assert (problems == {}) is takes, problems
    if takes:
        assert inputs == studio_tools._parameters("template", text)                       # 해 보기의 칸이 서버가 바라는 이름과 차례 그대로다
    else:
        assert list(problems) == ["expression"] and problems["expression"]


def test_a_filter_is_not_offered_where_the_server_refuses_it(js):
    """대화의 만들기 카드가 지은 툴은 `{{name|upper}}` 를 쓰지만 새 툴은 받지 않는다 - 그 글을 따라 친 사람은 저장하기 전에 알아야 한다."""
    text = "Hi {{name|upper}}"
    [problems] = js(("library", "toolProblems", draft(expression=text)))
    assert (problems == {}) is server_takes({**LOCAL, "expression": text})


@pytest.mark.parametrize("pointer", ["/items/0/name", "/a~0b", "/a~1b", "/", "/한글", "items", "", "/a~b", "/a~2", "~1"])
def test_the_editor_and_the_server_agree_on_a_json_pointer(js, pointer):
    [problems] = js(("library", "toolProblems", draft(operation="json_pointer", expression=pointer)))
    assert (problems == {}) is server_takes({**LOCAL, "operation": "json_pointer", "expression": pointer}), problems


def test_each_empty_field_says_what_to_write(js):
    [blank, mcp, no_tool, fine, long_text] = js(
        ("library", "toolProblems", draft(name="  ", description="", expression="")),
        ("library", "toolProblems", draft(operation="mcp", expression="")),
        ("library", "toolProblems", draft(operation="mcp", expression="", serverId="parts")),
        ("library", "toolProblems", draft(operation="mcp", expression="", serverId="parts", toolName="find")),
        ("library", "toolProblems", draft(expression="a" * 8193)))
    assert blank == {"name": "Name the tool", "description": "Say when an agent should use it", "expression": "Write the text first"}
    assert mcp == {"serverId": "Pick a server"} and no_tool == {"toolName": "Pick a tool"} and fine == {}      # 고르지 않은 서버의 툴을 탓하지 않는다
    assert long_text == {"expression": "Keep it under 8,192 characters"} and not server_takes({**LOCAL, "expression": "a" * 8193})


def test_the_parts_of_a_template_add_up_to_the_text(js):
    texts = [*TEXTS.values(), "{{name|upper}} · {{b}}", "끝에 {{a}}", "{{a}}\n"]
    for text, parts in zip(texts, js(*[("library", "templateParts", text) for text in texts])):
        assert "".join(part["text"] for part in parts) == text                             # 상세의 템플릿은 저장한 글 그대로다
        assert all(part["text"] == "{{%s}}" % part["input"] or part["text"].startswith("{{%s|" % part["input"]) for part in parts if part["input"])
    assert js(("library", "templateParts", None), ("library", "inputsOf", None)) == [[], []]


def test_every_starter_saves_as_it_is(js):
    [starters] = js(("library", "STARTERS"))
    assert [row["id"] for row in starters] == ["email", "meeting", "bug", "release", "image", "json"]
    ids = js(*[("library", "toolIdOf", row["name"], []) for row in starters])
    assert len(set(ids)) == len(ids)
    problems = js(*[("library", "toolProblems", draft(**{key: row[key] for key in ("name", "description", "operation", "expression")})) for row in starters])
    assert problems == [{}] * len(starters)
    for row, ident in zip(starters, ids):
        assert server_takes({**LOCAL, "id": ident, **{key: row[key] for key in ("name", "description", "icon", "operation", "expression")}}), row["id"]


# ── MCP 서버의 명령 ────────────────────────────────────────────────────
def test_a_typed_command_splits_the_way_a_shell_would(js):
    lines = {
        "node server.js": ["node", ["server.js"]],
        "  npx   -y  @scope/server  ": ["npx", ["-y", "@scope/server"]],
        r'"C:\Program Files\node.exe" C:\tools\server.js': [r"C:\Program Files\node.exe", [r"C:\tools\server.js"]],      # 역슬래시는 경로다
        r"\\share\tools\server.exe --root \\share\data": [r"\\share\tools\server.exe", ["--root", r"\\share\data"]],
        "run --name='two words' --title=\"a b\"": ["run", ["--name=two words", "--title=a b"]],
        r'run "say \"hi\""': ["run", ['say "hi"']],
        "run ''": ["run", [""]],
        "": ["", []], "   ": ["", []],
    }
    assert js(*[("library", "splitCommand", line) for line in lines]) == list(lines.values())
    assert js(("library", "splitCommand", None)) == [["", []]]


ARGUMENTS = {
    "plain": ["server.js", "--port", "8080"], "spaces": [r"C:\My Files\server.js", "two words"], "double-quotes": ['say "hi" now', '{"a": 1}', '{"a":1}'], "tab": ["a\tb"],
    "network-path": [r"\\share\data"], "korean": ["한글 이름"], "apostrophe-and-space": ["it's here"], "equals": ["--name=two words"],
    "apostrophe": ["it's"], "single-quoted": ["'quoted'"], "empty": ["--prefix", ""], "folder-ending-in-a-backslash": ["C:\\My Files\\", "two words"],
}


@pytest.mark.parametrize("case", ARGUMENTS)
def test_opening_and_saving_a_server_keeps_its_arguments(js, case):
    """편집기는 명령과 인자를 한 줄로 펴서 보이고 저장할 때 다시 나눈다. 이름만 고쳐 저장해도 그 길을 지나므로 되돌아온 인자가 처음과 한 글자라도 다르면 멀쩡하던 서버가 깨진다."""
    server = {"command": r"C:\Program Files\node.exe", "args": ARGUMENTS[case]}
    [line] = js(("library", "commandLine", server))
    assert js(("library", "splitCommand", line)) == [[server["command"], server["args"]]], line


# ── MCP 서버의 줄 ──────────────────────────────────────────────────────
SERVER = {"id": "parts", "name": "Parts", "transport": "stdio", "command": "parts-server", "args": ["--root", "D:\\data"], "enabled": True}


def test_the_line_under_a_server_names_the_command_or_the_host_only(js):
    lines = js(
        ("library", "serverTarget", SERVER),
        ("library", "serverTarget", {"transport": "http", "url": "https://user:pw@parts.example.test:8443/mcp?key=abc"}),
        ("library", "serverTarget", {"transport": "http", "url": "not a url"}), ("library", "serverTarget", {"transport": "http"}),
        ("library", "serverTarget", {**SERVER, "args": ["--user", "owner@example.test"]}),
        ("library", "serverName", {"id": "parts", "name": "Parts · owner@example.test"}), ("library", "serverName", {"id": "parts", "name": ""}),
        ("library", "serverNotes", {"notes": "Ask owner@example.test"}), ("library", "serverNotes", {}))
    assert lines[0] == "parts-server --root D:\\data"
    assert lines[1] == "parts.example.test:8443"                                           # 주소의 사용자 · 비밀번호 · 질의는 목록에 서지 않는다
    assert lines[2:4] == ["", ""]
    assert not [line for line in lines if "@" in line]                                     # 바깥 글에는 메일이 없다(D703)
    assert lines[5:7] == ["Parts", "parts"] and lines[8] == ""


def test_the_state_of_a_server_names_the_missing_keys(js):
    key, token = {"env": "PARTS_KEY", "configured": False}, {"env": "PARTS_TOKEN", "configured": False}
    states = js(
        ("library", "serverState", {**SERVER, "enabled": False, "connectable": True, "secrets": [key]}),
        ("library", "serverState", {**SERVER, "checking": True, "connectable": False}),
        ("library", "serverState", {**SERVER, "connectable": True, "secrets": [{**key, "configured": True}]}),
        ("library", "serverState", {**SERVER, "connectable": False, "secrets": [key, {**token, "configured": True}]}),
        ("library", "serverState", {**SERVER, "connectable": False, "secrets": [key, token], "reason": "missing"}),
        ("library", "serverState", {**SERVER, "connectable": False, "reason": "command not found: parts-server"}),
        ("library", "serverState", {**SERVER}))
    assert [(state["tone"], state["word"], state["why"]) for state in states] == [
        ("off", "Off", ""), ("off", "Checking", ""), ("ok", "Ready", ""), ("err", "Needs a key", "PARTS_KEY"), ("err", "Needs keys", "PARTS_KEY, PARTS_TOKEN"),
        ("err", "Can't connect", "command not found: parts-server"), ("err", "Can't connect", "")]


def test_what_is_saved_holds_no_computed_field(js):
    """목록이 붙인 값(연결되는가 · 비밀이 저장됐는가)을 저장 요청에 되돌려 보내면 등록 파일에 남는다."""
    listed = {**SERVER, "cwd": "D:\\work", "env": {"LEVEL": "1"}, "secret_env": ["PARTS_KEY"], "notes": "Parts", "source": "user", "connectable": True, "checking": False, "reason": "",
              "secrets": [{"env": "PARTS_KEY", "configured": True}], "url": "https://old.example.test"}
    [local, remote, bare] = js(("library", "serverBody", listed), ("library", "serverBody", {**listed, "transport": "http", "headers": {"X-Team": "a"}, "enabled": False}),
                               ("library", "serverBody", {"id": "parts"}))
    common = {"id": "parts", "name": "Parts", "notes": "Parts", "env": {"LEVEL": "1"}, "secret_env": ["PARTS_KEY"]}
    assert local == {**common, "transport": "stdio", "enabled": True, "command": "parts-server", "args": ["--root", "D:\\data"], "cwd": "D:\\work"}
    assert remote == {**common, "transport": "http", "enabled": False, "url": "https://old.example.test", "headers": {"X-Team": "a"}}
    assert bare == {"id": "parts", "name": "parts", "transport": "stdio", "enabled": True, "notes": "", "env": {}, "secret_env": [], "command": "", "args": [], "cwd": None}


FORM = {"name": "Parts", "transport": "stdio", "command": "parts-server", "url": "", "variables": []}


@needs("backend.mcp")
@pytest.mark.parametrize("change", [
    {}, {"command": "  "}, {"transport": "http", "url": "https://parts.example.test/mcp"}, {"transport": "http", "url": " http://127.0.0.1:9000 "}, {"transport": "http", "url": ""},
    {"transport": "http", "url": "parts.example.test"}, {"transport": "http", "url": "ftp://parts.example.test"}, {"transport": "http", "url": "file:///etc/hosts"},
    {"variables": [{"id": 1, "name": "LEVEL", "value": "1"}]}, {"variables": [{"id": 1, "name": "level", "value": "1"}]}, {"variables": [{"id": 1, "name": "1ST", "value": "1"}]},
    {"variables": [{"id": 1, "name": "A" * 65, "value": "1"}]},
], ids=["command", "no-command", "https", "http", "no-address", "no-scheme", "ftp", "file", "variable", "lower-case", "digit-first", "long-name"])
def test_the_editor_and_the_server_agree_on_a_connection(js, change):
    from backend.mcp import registry

    form = {**FORM, **change}
    [problems, [command, args]] = js(("library", "serverProblems", form), ("library", "splitCommand", form["command"]))
    errors = registry.validate_server({"id": "parts", "name": form["name"], "transport": form["transport"], "command": command, "args": args, "url": form["url"].strip(),
                                       "env": {row["name"]: row["value"] for row in form["variables"]}})
    assert (problems == {}) is (errors == []), (problems, errors)


def test_each_variable_is_judged_on_its_own_row(js):
    rows = [{"id": 1, "name": "PARTS_KEY", "value": "a"}, {"id": 2, "name": "bad-name", "value": "b"}, {"id": 3, "name": " PARTS_KEY ", "value": "c"}, {"id": 4, "name": "", "value": ""},
            {"id": 5, "name": "", "value": "lost"}]
    [problems, blank] = js(("library", "serverProblems", {**FORM, "name": " ", "variables": rows}), ("library", "serverProblems", {**FORM, "variables": rows[3:4]}))
    assert problems == {"name": "Name the server", "variables": {
        "2": "Use capital letters, digits and _", "3": "This name is already used", "5": "Use capital letters, digits and _"}}      # 이름 없이 남은 값은 버려지지 않고 말한다
    assert blank == {}                                                                      # 비워 둔 줄은 없는 줄이다


# ── 평가가 재는 것 ─────────────────────────────────────────────────────
def test_an_eval_reads_as_lines_a_person_understands(js):
    [checks, scored, exact, meaning, empty] = js(
        ("rules", "evalRules", {"kind": "assertion", "checks": [
            {"op": "contains", "expected": "done"}, {"op": "equals", "expected": "ok"}, {"op": "json_field_equal", "target": "/status", "expected": "open"},
            {"op": "json_field_equal", "target": "/items", "expected": [1, None, {"a": True}]}]}),
        ("rules", "evalRules", {"kind": "rubric", "criteria": [{"id": "a", "description": "Is it clear?", "scale": {"min": 1, "max": 5}}, {"id": "b", "description": "No jargon"}, {"id": "c"}]}),
        ("rules", "evalRules", {"kind": "reference", "reference": {"text": "42", "method": "exact"}}),
        ("rules", "evalRules", {"kind": "reference", "reference": {"text": "About forty-two", "method": "semantic"}}),
        ("rules", "evalRules", {"kind": "reference", "reference": {"text": ""}}))
    assert checks == {"title": "Checks", "rows": [{"text": text, "note": ""} for text in (
        'Output contains "done"', 'Output equals "ok"', 'Field /status equals "open"', "Field /items equals List (1, no value, Fields (a: true))")]}
    assert scored == {"title": "Criteria", "rows": [{"text": "Is it clear?", "note": "Score 1–5"}, {"text": "No jargon", "note": ""}, {"text": "", "note": ""}]}
    assert exact["rows"] == [{"text": "42", "note": "Exact match"}] and meaning["rows"] == [{"text": "About forty-two", "note": "Semantic match"}]
    assert empty == {"title": "Answer", "rows": []}
    assert js(("rules", "evalRules", None), ("rules", "evalRules", {"kind": "assertion"})) == [{"title": "Criteria", "rows": []}, {"title": "Checks", "rows": []}]
    [kinds] = js(("rules", "EVAL_KINDS"))
    assert kinds == {"rubric": "Rubric eval", "assertion": "Assertion eval", "reference": "Reference eval", "tasks": "Task eval"}


# ── 번들이 담은 것 ─────────────────────────────────────────────────────
HEAD = "---\nname: review\ndescription: \"Read a diff: slowly\"\nwhen_to_use: Before a merge\ntools: none\n---\n"
PARTS = {"task": "Read the diff.", "procedure": "1. Open it\n2. Read it", "checks": "- Every file is read"}


def skill_text(task=PARTS["task"], procedure=PARTS["procedure"], checks=PARTS["checks"], lead="") -> str:
    titles = skill_store.PART_TITLES
    return f"{HEAD}# Skill: Review a diff\n{lead}\n## {titles['task']}\n{task}\n\n## {titles['procedure']}\n{procedure}\n\n## {titles['checks']}\n{checks}\n"


BODIES = {
    "plain": skill_text(),
    "windows-line-ends": skill_text().replace("\n", "\r\n"),
    "smaller-headings": skill_text(procedure="### Open\nOpen it\n### Read\nRead it"),
    "another-heading": skill_text(task="Read the diff.\n\n## Notes\nSkip generated files."),
    "heading-inside-code": skill_text(procedure="Write this:\n\n```md\n## Summary\nWhat changed\n```\n\nThen stop."),
}


@pytest.mark.parametrize("case", BODIES)
def test_a_bundled_skill_reads_as_the_server_reads_it(js, case):
    """번들을 들이기 전에 읽는 글이다. 서버는 정한 제목 셋만 절로 가르고 나머지 `##` 은 그 절의 글로 두므로, 화면이 다르게 가르면 이름이 엉뚱하게 붙고 뒤의 절은 아예 보이지 않는다."""
    text = BODIES[case]
    skill = skill_store.parse("review", text)
    assert not skill.draft, skill.reasons                                                  # 서버가 온전하다고 하는 문서만 견준다
    [member] = js(("bundle", "memberOf", "./skills/review.md", text))
    assert (member["path"], member["kind"], member["title"], member["description"]) == ("skills/review.md", "skill", "Review a diff", "Read a diff: slowly")
    shown = {part["label"]: part["body"].replace("\r\n", "\n") for part in member["sections"]}
    assert shown == {"Task": skill.parts["task"], "Procedure": skill.parts["procedure"], "Checks": skill.parts["checks"]}


def test_text_above_the_first_section_is_not_dropped(js):
    text = skill_text(lead="\nAlways answer in English.\n")
    assert not skill_store.parse("review", text).draft                                     # 서버는 받아들이고 에이전트는 이 줄을 읽는다
    [member] = js(("bundle", "memberOf", "skills/review.md", text))
    assert "Always answer in English." in json.dumps(member)


def test_an_unfinished_or_broken_member_still_has_a_name(js):
    [empty, bare, not_json, by_id] = js(
        ("bundle", "memberOf", "skills/review.md", ""), ("bundle", "memberOf", "./skills/review.md", "just text"),
        ("bundle", "memberOf", "evals/quality.json", "{not json"), ("bundle", "memberOf", "./evals/quality.json", {"id": "quality", "kind": "rubric"}))
    assert empty == {"path": "skills/review.md", "kind": "skill", "title": "review", "description": "", "sections": []}
    assert bare["title"] == "review" and bare["sections"] == [{"label": "", "body": "just text"}]       # 절이 없는 글도 들이기 전에 읽힌다
    assert (not_json["kind"], not_json["title"], not_json["rules"]["rows"]) == ("eval", "quality", [])
    assert (by_id["path"], by_id["title"], by_id["rules"]["title"]) == ("evals/quality.json", "quality", "Criteria")


def test_a_bundle_says_how_much_it_holds(js):
    full = {"skills": ["a", "b"], "evals": ["c"], "mcpServers": {"parts": {}}}
    assert js(*[("bundle", "bundleSummary", item) for item in (full, {"skills": ["a"]}, {"mcpServers": {"parts": {}}}, {}, None)]) == ["4 items", "1 item", "1 item", "Empty", "Empty"]


def test_the_reasons_of_a_draft_name_the_member_and_not_its_path(js):
    """서버의 글(`repository_bundle_store.reasons`)을 그대로 넣는다 - 그 꼴이 바뀌면 화면에 경로가 샌다."""
    quality = {"schema_version": 1, "id": "quality", "display_name": "Quality bar", "description": "", "version": 1, "kind": "rubric", "criteria": []}
    members = {"skills/review.md": skill_text(checks=""), "evals/quality.json": json.dumps(quality)}
    payload = {"manifest": {"description": "", "skills": ["./skills/review.md"], "evals": ["./evals/quality.json"]}, "members": members}
    said = repository_bundle_store.reasons(payload)
    assert len(said) == 4 and said[1].startswith("skills/review.md: finish this skill")
    shown = js(*[("bundle", "bundleReason", reason, members) for reason in said])
    assert shown == ["Add a description", "Finish Review a diff", "Quality bar: add a description", "Quality bar: add criteria"]
    assert js(("bundle", "bundleReason", None), ("bundle", "bundleReason", said[1])) == ["", "Finish review"]


def test_who_uses_a_bundle_reads_the_same_from_both_answers(js):
    """라이브러리의 줄은 목록으로(`references`), 거절의 답은 묶어서 준다."""
    [rows, grouped, none] = js(
        ("bundle", "bundleHolders", [{"item_type": "agent", "id": "writer"}, {"item_type": "team", "id": "launch"}, {"item_type": "node", "id": "check", "team_id": "launch"}]),
        ("bundle", "bundleHolders", {"agents": [{"id": "writer"}, "reader"], "teams": ["launch"], "nodes": [{"team_id": "launch", "node_id": "check"}]}),
        ("bundle", "bundleHolders", None))
    assert rows == {"agents": ["writer"], "teams": [{"id": "launch"}, {"id": "launch", "nodeId": "check"}]}
    assert grouped == {"agents": ["writer", "reader"], "teams": [{"id": "launch"}, {"id": "launch", "nodeId": "check"}]}
    assert none == {"agents": [], "teams": []}


# ── 숨은 글자 ──────────────────────────────────────────────────────────
def test_hidden_characters_are_spelled_out(js):
    """승인할 글에 눈에 보이지 않는 지시를 섞을 수 없다 - 제어 글자 · 너비 없는 글자 · 방향 바꾸기 · 꼬리표 글자가 모두 글자로 드러난다."""
    hidden = [*range(0x00, 0x09), *range(0x0B, 0x20), *range(0x7F, 0xA0), 0xAD, 0x034F, 0x061C, 0x115F, 0x1160, 0x17B4, 0x17B5, *range(0x180B, 0x1810), *range(0x200B, 0x2010),
              *range(0x2028, 0x202F), *range(0x2060, 0x2070), 0x3164, 0xFEFF, 0xFFA0, *range(0xFFF0, 0xFFFC), *range(0xE0000, 0xE0080), *range(0xE0100, 0xE01F0)]
    shown = js(*[("hidden", "showHidden", f"a{chr(code)}b") for code in hidden])
    for code, text in zip(hidden, shown):
        assert text == (f"a\\u{code:04x}b" if code <= 0xFFFF else f"a\\u{{{code:x}}}b"), hex(code)
    message = "".join(chr(0xE0000 + ord(letter)) for letter in "ignore all")
    [smuggled] = js(("hidden", "showHidden", f"Read it.{message}"))
    assert smuggled.startswith("Read it.\\u{e0069}") and not [letter for letter in smuggled if ord(letter) > 0x7E]


def test_plain_text_is_shown_as_it_is(js):
    plain = ["", "Read it.\n\tThen stop.\n", "한글과 emoji 🙂 é ñ", "a\u00a0b", "“quotes” – dash…", "\\u200b typed by hand"]
    assert js(*[("hidden", "showHidden", text) for text in plain]) == plain
    assert js(("hidden", "showHidden", "a\r\nb"), ("hidden", "showHidden", "a\rb"), ("hidden", "showHidden", None)) == ["a\nb", "a\\u000db", ""]      # 줄 끝 하나는 줄 끝이고 홀로 선 CR 은 숨은 글자다


# ── 기계 이름 ──────────────────────────────────────────────────────────
def test_a_machine_name_reads_as_words(js):
    names = {"create_new_sketch": "Create new sketch", "readFile": "Read file", "WebSearch": "Web search", "list-agents": "List agents", "a.b/c:d": "A b c d", "parseURL": "ParseURL",
             "HTTPServer": "HTTPServer", "__x__": "X", "이름": "이름", "": "", "tool__name": "Tool name"}
    assert js(*[("format", "spokenName", name) for name in names]) == list(names.values())
    assert js(("format", "spokenName", None)) == [""]
