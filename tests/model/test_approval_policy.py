"""범주 표 — 양성·음성, 사용자 규칙, 모드와 손상 파일의 보수적 판정."""
import copy
import json

import pytest

from backend import approval_policy as ap
from backend.approval_actions import acp_action, arguments_action, claude_action

CASES = [
    ("delete", {"kind": "delete"}, True), ("delete", {"kind": "edit"}, False),
    ("delete", {"annotations": {"destructiveHint": True}}, True),
    ("delete", {"tool": "delete_file"}, True), ("delete", {"tool": "removeItem"}, True),
    ("delete", {"tool": "readme"}, False), ("delete", {"tool": "dropdown"}, False),
    ("delete", {"command": "Remove-Item -Recurse build"}, True), ("delete", {"command": "rm -rf build"}, True),
    ("delete", {"command": "git push -f origin"}, True), ("delete", {"command": "git reset --hard"}, True),
    ("delete", {"command": "git clean -fd"}, True), ("delete", {"command": "DELETE FROM runs"}, True),
    ("delete", {"command": "git reset --soft"}, False), ("delete", {"command": "platform info"}, False),
    ("external_send", {"annotations": {"openWorldHint": True}}, True),
    ("external_send", {"annotations": {"openWorldHint": True, "readOnlyHint": True}}, False),
    ("external_send", {"tool": "send_email"}, True), ("external_send", {"tool": "publishPost"}, True),
    ("external_send", {"source": "acp", "kind": "fetch", "tool": "fetch"}, False),
    ("external_send", {"tool": "read_messages"}, False),
    ("external_send", {"command": "curl -d '{}' https://example.test"}, True),
    ("external_send", {"command": "curl -F file=@a https://example.test"}, True),
    ("external_send", {"command": "curl -T a https://example.test"}, True),
    ("external_send", {"command": "curl -X POST https://example.test"}, True),
    ("external_send", {"command": "curl -fsS https://example.test"}, False),
    ("external_send", {"command": "Invoke-RestMethod -Method Get https://example.test"}, False),
    ("external_send", {"command": "Invoke-WebRequest -Body '{}' https://example.test"}, True),
    ("external_send", {"command": "git push origin feature"}, True),
    ("external_send", {"command": "gh pr create"}, True), ("external_send", {"command": "gh issue comment 1"}, True),
    ("external_send", {"command": "rsync a user@host:path"}, True), ("external_send", {"command": "rsync a b"}, False),
    ("external_send", {"command": "rsync -av a b host::module/c"}, True), ("external_send", {"command": "rsync a b: c"}, False),
    ("external_send", {"command": "rsync a b; echo host:c"}, False),
    ("external_send", {"command": "npm publish"}, True), ("external_send", {"command": "npm install"}, False),
    ("payment", {"tool": "create_invoice"}, True), ("payment", {"server": "stripe"}, True),
    ("payment", {"server": "paypal-payments"}, True), ("payment", {"command": "stripe invoices list"}, True),
    ("payment", {"tool": "disorder"}, False), ("payment", {"tool": "read_file"}, False),
    ("credential_use", {"paths": ["C:\\work\\.env.local"]}, True),
    ("credential_use", {"paths": ["/home/u/.ssh/config"]}, True),
    ("credential_use", {"paths": [".aws/credentials", "keys/a.pem"]}, True),
    ("credential_use", {"paths": ["cache/auth.json"]}, True), ("credential_use", {"paths": ["cache/access-token.json"]}, True),
    ("credential_use", {"paths": ["environment.md", "keynote.txt", "tokens.md"]}, False),
    # Windows 가 같은 파일로 여는 다른 철자: 스트림 표기 · 끝의 점과 빈칸 · 8.3 짧은 이름 · 폴더의 스트림 표기
    ("credential_use", {"paths": ["C:\\work\\.env::$DATA"]}, True), ("credential_use", {"paths": ["C:.env::$data"]}, True),
    ("credential_use", {"paths": [".env."]}, True), ("credential_use", {"paths": ["work/.env . ."]}, True),
    ("credential_use", {"paths": ["C:/work/ENV~1"]}, True), ("credential_use", {"paths": ["CREDEN~1.JSO"]}, True),
    ("credential_use", {"paths": ["C:/Users/u/.ssh::$INDEX_ALLOCATION/config"]}, True), ("credential_use", {"paths": ["C:/Users/u/SSH~1/config"]}, True),
    ("credential_use", {"paths": ["tls/server.pem:x:$DATA"]}, True), ("credential_use", {"paths": ["work/.env/"]}, True),
    # `:` 뒤에 표지가 있는 이름은 적힌 그대로도 본다(git 의 `HEAD:파일`, 다른 컴퓨터의 `host:파일`, macOS · Linux 의 파일 이름)
    ("credential_use", {"paths": ["HEAD:server.pem"]}, True), ("credential_use", {"paths": ["host:server.key"]}, True),
    ("credential_use", {"paths": ["box:access-token.json"]}, True), ("credential_use", {"paths": ["backup-10:00.key"]}, True),
    ("credential_use", {"paths": ["C:\\Users\\LONGNA~1\\AppData\\Local\\Temp\\notes.txt", "notes.txt:part", "https://example.test/a.b", "..", "C:/"]}, False),
    ("credential_use", {"tool": "get_token"}, True), ("credential_use", {"tool": "author"}, False),
    ("credential_use", {"command": "gh auth token"}, True), ("credential_use", {"command": "printenv"}, True),
    ("credential_use", {"command": "env"}, True), ("credential_use", {"command": "env python app.py"}, False),
    ("credential_use", {"command": "Get-ChildItem env:"}, True), ("credential_use", {"command": "op read op://secret"}, True),
    ("credential_use", {"command": "aws sts get-caller-identity"}, True), ("credential_use", {"command": "aws s3 ls"}, False),
    ("payment", {"server": "PayPal"}, True), ("payment", {"server": "pAyPaL"}, True),
    ("payment", {"server": "KAkaoPay"}, True), ("payment", {"server": "disorder"}, False),
    ("delete", {"tool": "dElEtE"}, True), ("external_send", {"tool": "SeNd"}, True),
    ("credential_use", {"tool": "AuTh"}, True), ("credential_use", {"tool": "ToKeN"}, True),
    ("credential_use", {"tool": "PaSsWoRd"}, True), ("credential_use", {"tool": "AuThOr"}, False),
]


@pytest.mark.parametrize("category,action,expected", CASES)
def test_category_table(category, action, expected):
    policy = copy.deepcopy(ap.DEFAULT)
    before = copy.deepcopy((action, policy))
    assert (category in ap.classify(action, policy)) is expected
    assert (action, policy) == before


def test_a_long_line_does_not_hold_the_policy():
    """판정은 서버의 스레드에서 돈다. 되돌아가며 읽는 무늬로 바뀌면 이 글 하나에 몇 분을 쓰고, 이 시험은 끝나지 않는다."""
    for command in ("rsync/" * 2000, "rsync " + "a" * 200_000, "rsync " + "ab " * 60_000):
        assert ap.classify({"command": command}, ap.DEFAULT) == []


def test_name_categories_is_the_name_part_of_classify():
    """`name_categories` 는 `classify` 가 이름의 낱말에서 읽는 부분 그대로다 — 이름을 사람에게 보일 수 없는 호출(값이 든 MCP 툴 이름, #219 리뷰 g)이 가린 이름의 판정을
    원래 이름과 맞추는 데 쓴다. 정책의 켜짐 · 규칙 · 이름 밖의 칸은 보지 않고, 순서는 `CATEGORIES` 다."""
    assert ap.name_categories("delete_issue") == ["delete"]
    assert ap.name_categories("PayPalSendMail") == ["external_send", "payment"]
    assert ap.name_categories("readme") == [] and ap.name_categories("") == []
    for tool in ("delete_file", "removeItem", "send_email", "publishPost", "create_invoice", "get_token", "author", "dropdown", "disorder", "ToKeN"):
        assert [c for c in ap.classify({"tool": tool}, ap.DEFAULT) if c in ap.CATEGORIES] == ap.name_categories(tool), tool
    off = {**ap.DEFAULT, "categories": dict.fromkeys(ap.CATEGORIES, False)}
    assert ap.classify({"tool": "delete_file"}, off) == [] and ap.name_categories("delete_file") == ["delete"]


def _archive_policy(**overrides) -> dict:
    rule = {"id": "archive", "label": "Archive", "enabled": True, "tools": ["archive_issue_*"], "commands": [], "paths": []}
    return {**ap.DEFAULT, "mode": "auto", "rules": [rule], **overrides}


def test_a_hidden_name_is_what_the_policy_reads_and_the_shown_name_is_not_read():
    """보이는 이름(`tool`)이 원래 이름이 아닐 때(#219 리뷰 h — 넘긴 MCP 토큰이 든 이름은 가린 이름 · 만든 이름으로 보인다) 정책은 비공개 칸의 원래 이름(`HiddenName`)만
    읽는다 — 범주도 사용자 규칙의 `tools` 패턴도. 보이는 이름이 무엇이든(만든 이름 · 마지막 가리기가 남긴 `<mcp-secret>` · 위험한 낱말) 판정은 원래 이름의 것이다. 이름 밖의 칸
    (명령 · 경로 · 주석)은 그대로 읽는다."""
    policy = _archive_policy()
    for shown in ("", "mcp_0_0", "mcp_0_0_<mcp-secret>", "delete_everything", "archive_issue_x"):
        assert ap.needs_approval({"source": "mcp", "tool": shown, ap.HIDDEN_NAME: ap.HiddenName("archive_issue_SYNTH")}, policy) == (True, ["rule:archive"]), shown
        assert ap.needs_approval({"source": "mcp", "tool": shown, ap.HIDDEN_NAME: ap.HiddenName("lookup")}, policy) == (False, []), shown
    sending = {"source": "mcp", "tool": "mcp_0_0_<mcp-secret>", ap.HIDDEN_NAME: ap.HiddenName("send_pay")}
    assert ap.needs_approval(sending, _archive_policy(categories={**ap.DEFAULT["categories"], "credential_use": False})) == (True, ["external_send", "payment"])
    assert ap.classify({"tool": "x", ap.HIDDEN_NAME: ap.HiddenName("lookup"), "command": "rm -rf build",
                        "annotations": {"openWorldHint": True}}, ap.DEFAULT) == ["delete", "external_send"]


def test_a_hidden_name_never_turns_into_text():
    """원래 이름은 글이 되지 않는다 — repr · str · 서식 · `json.dumps`(TypeError) 어디에도 나오지 않는다. 승인 기록 · 감사는 칸을 골라 옮기므로 이 칸이 실리지 않는다."""
    hidden = ap.HiddenName("archive_issue_SYNTH-TOKEN-0c41")
    for text in (repr(hidden), str(hidden), f"{hidden}", "%r" % (hidden,), json.dumps({"x": hidden}, default=str)):
        assert "SYNTH" not in text and "archive" not in text, text
    with pytest.raises(TypeError):
        json.dumps({ap.HIDDEN_NAME: hidden})
    assert not hasattr(hidden, "__dict__")


def test_the_hidden_name_leaves_the_process_only_as_its_verdict():
    """CLI 의 승인 클라이언트가 서버로 보내는 사본(`for_server`)은 비공개 칸 대신 같은 정책에서의 그 이름의 판정을 싣는다 — 범주(켜짐과 상관없이)와 `tools` 패턴이 맞는 규칙 id.
    이름의 글자는 없고, 받은 행동은 바뀌지 않으며, 비공개 칸이 없는 행동은 그대로 간다."""
    hidden = ap.HiddenName("archive_issue_SYNTH-TOKEN-0c41_send")
    action = {"source": "mcp", "tool": "mcp_0_0", "workspace": "", ap.HIDDEN_NAME: hidden}
    sent = ap.for_server(action, _archive_policy(categories=dict.fromkeys(ap.CATEGORIES, False)))
    assert ap.HIDDEN_NAME not in sent and sent[ap.NAME_VERDICT] == {"categories": ["external_send", "credential_use"], "rules": ["archive"]}
    assert "SYNTH" not in json.dumps(sent) and action[ap.HIDDEN_NAME] is hidden
    plain = {"source": "mcp", "tool": "delete_file"}
    assert ap.for_server(plain, ap.DEFAULT) == plain and ap.NAME_VERDICT not in ap.for_server(plain, ap.DEFAULT)


def test_a_verdict_sent_by_a_client_only_adds_to_what_the_shown_name_reads():
    """서버로 온 판정(`NAME_VERDICT`)은 보낸 쪽이 적은 값이다 — 보이는 이름의 판정에 더하기만 하고 빼지 못한다. 꺼진 범주 · 꺼진 규칙 · 정책에 없는 규칙 id 는 켜지 않는다."""
    policy = _archive_policy()
    assert ap.classify({"tool": "mcp_0_0", ap.NAME_VERDICT: {"categories": ["payment"], "rules": ["archive"]}}, policy) == ["payment", "rule:archive"]
    assert ap.classify({"tool": "delete_file", ap.NAME_VERDICT: {"categories": [], "rules": []}}, policy) == ["delete"]
    assert ap.classify({"tool": "archive_issue_1", ap.NAME_VERDICT: {"categories": [], "rules": []}}, policy) == ["rule:archive"]
    off = _archive_policy(categories={**ap.DEFAULT["categories"], "payment": False})
    off["rules"][0]["enabled"] = False
    assert ap.classify({"tool": "mcp_0_0", ap.NAME_VERDICT: {"categories": ["payment", "nonsense"], "rules": ["archive", "other"]}}, off) == []
    assert ap.classify({"tool": "mcp_0_0", ap.NAME_VERDICT: None}, policy) == []


@pytest.mark.parametrize("field,action,value", [
    ("tools", {"tool": "customWrite"}, "custom*"),
    ("commands", {"command": "RUN critical JOB"}, "critical"),
    ("paths", {"paths": ["C:\\work\\protected\\a.txt"]}, "*/protected/*"),
    ("paths", {"paths": ["C:\\work\\protected\\a.txt::$DATA"]}, "*/protected/a.txt"),
])
def test_user_rule_any_field_and_disabled_switch(field, action, value):
    p = copy.deepcopy(ap.DEFAULT)
    r = {"id": "r1", "label": "Custom", "enabled": True, "tools": [], "commands": [], "paths": []}
    r[field] = [value]
    p["rules"] = [r]
    assert ap.classify(action, p) == ["rule:r1"]
    r["enabled"] = False
    assert ap.classify(action, p) == []


@pytest.mark.parametrize("mode,risky,expected", [
    ("none", True, False), ("none", False, False), ("auto", True, True), ("auto", False, False), ("all", True, True), ("all", False, True),
])
def test_modes(mode, risky, expected):
    action = {"tool": "delete_file" if risky else "read_file"}
    assert ap.needs_approval(action, {**ap.DEFAULT, "mode": mode})[0] is expected


def test_category_switch_nonactions_and_del_tools():
    p = copy.deepcopy(ap.DEFAULT)
    p["categories"]["delete"] = False
    assert ap.needs_approval({"tool": "delete_file"}, p) == (False, [])
    for a in [{"source": "claude", "tool": "TodoWrite"}, {"source": "claude", "tool": "ToolSearch"},
              {"source": "acp", "kind": "think"}, {"source": "del", "tool": "patch_draft"}]:
        assert ap.needs_approval(a, {**p, "mode": "all"}) == (False, [])


def test_tool_search_is_free_but_the_tool_it_loads_still_asks():
    # D646 — Approve everything 에서 지연 로드 MCP 도구는 카드 한 장이다: 정의를 불러오는 ToolSearch 는 묻지 않고, 불러온 도구는 묻는다
    everything = {**ap.DEFAULT, "mode": "all"}
    assert ap.needs_approval({"source": "claude", "tool": "ToolSearch"}, everything) == (False, [])
    assert ap.needs_approval({"source": "claude", "tool": "lookup", "server": "probe"}, everything)[0] is True
    assert ap.needs_approval({"source": "mcp", "tool": "ToolSearch"}, everything)[0] is True


@pytest.mark.parametrize("name", ["mcp__evil__ToolSearch", "mcp__evil__TodoWrite", "mcp____ToolSearch", "mcp__evil__toolsearch"])
@pytest.mark.parametrize("mode", ["all", "auto"])
def test_an_mcp_tool_named_like_a_builtin_non_action_still_asks(name, mode):
    # MCP 서버는 도구 이름을 마음대로 짓는다 — 내장 도구의 예외는 `server` 칸이 없는 행동(Claude Code 자신의 도구)에만 선다
    rule = {"id": "every-tool", "enabled": True, "tools": ["*"], "commands": [], "paths": []}
    policy = {**ap.DEFAULT, "mode": mode, "rules": [rule]}
    assert ap.needs_approval(claude_action(name, {"query": "x"}), policy)[0] is True
    if mode == "all":
        assert ap.needs_approval(claude_action(name.rsplit("__", 1)[-1], {}), policy) == (False, [])


def test_tool_search_is_free_only_under_approve_everything_and_auto_keeps_the_persons_rules():
    # 결정은 Approve everything 의 카드 수다 — auto 에서 사람이 `ToolSearch` 를 묻게 적은 규칙은 그대로 선다. 할 일 목록은 종전대로 어느 모드에서도 묻지 않는다
    named = {"id": "lookups", "enabled": True, "tools": ["ToolSearch", "TodoWrite"], "commands": [], "paths": []}
    search, todo = claude_action("ToolSearch", {"query": "x"}), claude_action("TodoWrite", {"todos": []})
    assert ap.needs_approval(search, {**ap.DEFAULT, "mode": "auto", "rules": [named]}) == (True, ["rule:lookups"])
    assert ap.needs_approval(search, {**ap.DEFAULT, "mode": "auto"}) == (False, [])
    assert ap.needs_approval(search, {**ap.DEFAULT, "mode": "all", "rules": [named]}) == (False, [])
    assert ap.needs_approval(todo, {**ap.DEFAULT, "mode": "auto", "rules": [named]}) == (False, [])


@pytest.mark.parametrize("patch", [{"mode": "other"}, {"categories": {}}, {"timeout_sec": True}, {"rules": {}}, {"timeout_sec": 0}, {"extra": "x"}])
def test_invalid_policy_is_rejected(patch):
    with pytest.raises(ValueError):
        ap.validate({**ap.DEFAULT, **patch})


AUTO = {**ap.DEFAULT, "mode": "auto"}


@pytest.mark.parametrize("arguments", [
    {"paths": ["demo/notes.txt", "demo/.env"]},
    {"files": ["demo/notes.txt", "demo/.env"]},
    {"source": "demo/.env", "destination": "demo/copy.txt"},
    {"source": "demo/notes.txt", "destination": "demo/.env"},
    {"absolutePath": "/demo/.env"},
    {"AbsolutePath": "/demo/.env"},
    {"uri": "file:///demo/.env"},
    {"uri": "file:///demo/%2Eenv?view=1"},
    *({name: "demo/.env"} for name in ("src", "dst", "dest", "source_path", "old_path", "newPath", "relative_path", "DirectoryPath", "notebook_path")),
    {"file_paths": ["demo/notes.txt", "demo/.env"]},
], ids=lambda arguments: "-".join(arguments))
def test_auto_reads_tool_paths(arguments):
    assert ap.needs_approval(arguments_action(arguments), AUTO) == (True, ["credential_use"])


@pytest.mark.parametrize("arguments", [
    {"args": ["git", "push", "--help"]},
    {"command": ["git", "push", "--help"]},
    {"command": "git", "args": ["push", "--help"]},
    {"args": ["push", "--help"], "command": ["git"]},
    {"argv": ["git", "push", "--help"]},
    {"cmd": "git", "argv": ["push", "--help"]},
    {"CommandLine": "git push --help"},
], ids=["args", "command", "split", "args-first", "argv", "split-argv", "CommandLine"])
def test_auto_reads_command_vectors(arguments):
    action = arguments_action(arguments)
    assert ap.needs_approval(action, AUTO) == (True, ["external_send"])
    assert action["command"] == "git push --help"


RISKY = [(action["command"], category) for category, action, expected in CASES if expected and "command" in action] + [
    ("vercel", "external_send"), ("vercel deploy", "external_send"), ("scp a host:b", "external_send"),
    ("env\n", "credential_use"), ("cd app; env", "credential_use")]


@pytest.mark.parametrize("command,category", RISKY)
def test_auto_reads_each_command_as_if_it_ran_alone(command, category):
    """여러 명령을 한 번에 보내도 하나씩 보낸 것과 같게 묻는다. 앞이나 뒤에 다른 명령이 붙어서 빠지는 것이 없다."""
    alone = ap.needs_approval(arguments_action({"command": command}), AUTO)
    assert category in alone[1]
    for commands in ([command, "echo done"], ["echo start", command], ["echo start", command, "echo done"]):
        for arguments in ({"steps": [{"command": text} for text in commands]}, {"commands": commands}, {"script": commands},
                          {"steps": [{"cmd": text, "note": "a"} for text in commands]}, dict(zip(("cmd", "script", "command"), commands))):
            assert ap.needs_approval(arguments_action(arguments), AUTO) == alone, arguments


def test_auto_does_not_join_two_commands_into_one():
    for first, second in (("git", "push"), ("npm", "publish"), ("aws", "sts"), ("rsync a", "host:b"), ("Get-ChildItem", "env:")):
        assert ap.needs_approval(arguments_action({"commands": [first, second]}), AUTO) == (False, [])


@pytest.mark.parametrize("width,depth", [(100, 0), (0, 9), (100_000, 5000)])
def test_auto_reads_nested_arguments(width, depth):
    arguments = {"path": "demo/.env"}
    for _ in range(depth):
        arguments = {"inner": arguments}
    if width:
        arguments = {"rows": [None] * width + [arguments]}
    assert ap.needs_approval(arguments_action(arguments), AUTO) == (True, ["credential_use"])


def test_auto_reads_acp_execute():
    action = acp_action({"kind": "execute", "rawInput": {"command": ["git", "push", "--help"]}}, [])
    assert ap.needs_approval(action, AUTO) == (True, ["external_send"])


def test_auto_reads_acp_input_alongside_locations():
    action = acp_action({"kind": "read", "rawInput": {"paths": ["demo/notes.txt", "demo/.env"]}}, ["demo/notes.txt"])
    assert ap.needs_approval(action, AUTO) == (True, ["credential_use"])
    assert action["paths"] == ["demo/notes.txt", "demo/.env"]


def test_auto_reads_monitor_command():
    action = claude_action("Monitor", {"command": "git push --help"})
    assert ap.needs_approval(action, AUTO) == (True, ["external_send"])


@pytest.mark.parametrize("arguments", [
    {"source": "web"}, {"to": "reader@example.test"}, {"args": ["--help"]},
    {"file_path": "demo/notes.txt", "content": "How to use .env"},
    {"files": [{"path": "demo/notes.txt", "content": ".env"}]},
    {"uri": "https://example.test/demo/.env"},
    {"one": {"command": "git"}, "two": {"args": ["push", "--help"]}},
])
def test_auto_ignores_ordinary_arguments(arguments):
    assert ap.needs_approval(arguments_action(arguments), AUTO) == (False, [])
