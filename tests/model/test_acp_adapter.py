"""ACP 어댑터(D135) — 에이전트를 ACP 서버로 띄워 세션을 열고, 승인 요청에 노드의 권한으로 답하고, 턴을 거둔다.

실 에이전트는 안 띄운다. 자식 프로세스는 가짜 ACP 에이전트(`tests/_acp_agent.py`, 표준 라이브러리만)이고, 그 모양은 2026-09-28 에
이 기계의 kimi·grok·opencode·hermes 에서 본 것이다(에이전트의 요청 id 는 0 부터, 경로는 승인 요청 뒤에 온다, 없는 모델 이름도
받아들인다 …). 여기서 잠그는 것:
  - 답은 마지막 도구 호출 뒤의 글이다. 다시 연 세션이 재생하는 옛 글은 답이 아니다.
  - 승인 요청은 도구의 kind 와 경로로 가른다. 거절은 지켜지고, 거듭 묻는 에이전트는 턴을 끊는다.
  - 모드·모델·강도는 에이전트가 광고한 것만 보낸다. 없으면 호출이 실패한다(조용히 다른 값으로 돌지 않는다).
  - 시간 초과·정지·에이전트의 죽음에서 프로세스를 남기지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import folder_trust, harness_capabilities
from backend.executor.adapters import adapter_capabilities, adapter_target, build_adapter, permission_enforcement
from backend.executor.adapters import acp_cli
from backend.executor.adapters.acp_cli import AcpCLIAdapter, decide, paths_of, tokens_of
from backend.executor.adapters.base import is_auth_error, is_no_retry_error

from _paths import REPO_ROOT

PY = getattr(sys, "_base_executable", None) or sys.executable
AGENT = str(REPO_ROOT / "tests" / "_acp_agent.py")
ASK_OPTIONS = [{"optionId": "always", "name": "Always", "kind": "allow_always"},
               {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
               {"optionId": "no", "name": "Reject", "kind": "reject_once"}]


@pytest.fixture
def ws(tmp_path):
    folder = tmp_path / "ws"
    folder.mkdir()
    return folder


def entry(tmp_path: Path, scenario: dict, **acp) -> dict:
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps({**scenario, "log": str(tmp_path / "agent.log")}), encoding="utf-8")
    return {"id": "fake-acp", "interface": "cli", "adapter": "acp", "command": PY, "agentic": True,
            "cli_model": "agent-default", "submodels": ["agent-default"], "supports_session": True,
            "acp": {"args": [AGENT, str(path)], **acp}}


def received(tmp_path: Path) -> list[dict]:
    log = tmp_path / "agent.log"
    if not log.is_file():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]


def sent(tmp_path: Path, method: str) -> list[dict]:
    return [row["params"] for row in received(tmp_path) if row.get("method") == method]


async def call(tmp_path, ws, scenario, *, node=None, acp=None, **kw):
    kw.setdefault("timeout", 30.0)
    adapter = AcpCLIAdapter(entry(tmp_path, scenario, **(acp or {})))
    return await adapter.call("QUESTION", {"id": "n", **(node or {})}, ws, **kw)


def write_step(ws: Path, name: str = "hello.txt") -> dict:
    return {"write": {"path": str(ws / name), "text": "hi"}}


# ── 턴 ─────────────────────────────────────────────────────────────────
async def test_the_answer_is_the_text_after_the_last_tool_call(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [
        {"think": "The user wants a file.\n"},
        {"say": "I'll write the file."},
        {"tool": {"toolCallId": "t1", "title": "Write", "kind": "edit", "status": "pending"}},
        {"tool_update": {"toolCallId": "t1", "status": "completed"}},
        {"say": "DO"}, {"think": "Almost there."}, {"say": "NE"}]})
    assert res.ok, res.error
    assert res.text == "DONE", "도구 호출 앞의 글은 곁말이고, 생각은 답을 가르지 않는다"
    assert res.session_token == "sess-1"
    assert res.native["acp"]["agent"] == {"name": "fake-agent", "version": "9.9.9"}
    assert res.native["acp"]["tool_calls"] == {"edit": 1} and res.native["acp"]["stop_reason"] == "end_turn"
    assert res.tokens == {} and res.tokens_estimated is True


async def test_a_new_message_id_starts_a_new_answer(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [{"say": "Looking into it.", "id": "m1"},
                                             {"say": "The answer ", "id": "m2"}, {"say": "is 4.", "id": "m2"}]})
    assert res.ok and res.text == "The answer is 4."


async def test_an_answer_before_the_last_tool_call_is_still_found(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [
        {"say": "The answer is 4."},
        {"tool": {"toolCallId": "t1", "title": "TodoList", "kind": "other"}},
        {"tool_update": {"toolCallId": "t1", "status": "completed"}}]})
    assert res.ok and res.text == "The answer is 4."


async def test_noise_and_vendor_notifications_do_not_break_the_turn(tmp_path, ws):
    res = await call(tmp_path, ws, {"banner": ["Welcome to fake agent v9", "{not json"], "turn": [
        {"notify": {"method": "_x.ai/session_notification", "params": {"kind": "retry"}}},
        {"raw": "plain log line on stdout"},
        {"stderr": "warming up\n"},
        {"say": "PONG"}]})
    assert res.ok and res.text == "PONG"
    assert "warming up" in res.raw


async def test_the_prompt_carries_the_identity_and_the_role(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [{"say": "ok"}]}, system_prompt="IDENTITY", context_md="ROLE")
    assert res.ok
    (prompt,) = sent(tmp_path, "session/prompt")
    assert prompt["sessionId"] == "sess-1"
    assert prompt["prompt"] == [{"type": "text", "text": "IDENTITY\n\nROLE\n\nQUESTION"}]


async def test_the_session_opens_in_the_workspace_without_client_tools(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [{"say": "ok"}]})
    assert res.ok
    (init,) = sent(tmp_path, "initialize")
    assert init["protocolVersion"] == 2 and init["clientInfo"]["name"] == "nabla"
    assert init["clientCapabilities"] == {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}
    (new,) = sent(tmp_path, "session/new")
    assert Path(new["cwd"]) == ws.resolve() and new["mcpServers"] == [] and "_meta" not in new


@pytest.mark.parametrize("family", ["kimi", "grok"])
@pytest.mark.parametrize("mode", ["isolated", "inherit"])
async def test_family_isolation_reaches_the_acp_process(tmp_path, ws, sealed_home, monkeypatch, family, mode):
    from backend.executor.adapters import isolation

    family_key = {"kimi": "KIMI_CODE_HOME", "grok": "GROK_HOME"}[family]
    monkeypatch.setenv(family_key, str(sealed_home / "vendor"))
    launch = acp_cli.acp.AcpConnection.open
    seen = {}

    async def capture(argv, *, env, **kwargs):
        for key in (family_key, "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "GROK_CLAUDE_MCPS_ENABLED"):
            seen[key] = env.get(key)
        return await launch(argv, env=env, **kwargs)

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "open", capture)
    res = await call(tmp_path, ws, {"turn": [{"say": "OK"}]}, node={"harness_mode": mode},
                     acp={"family": family, "isolate_home": family == "kimi"})

    assert res.ok
    if mode == "isolated":
        assert Path(seen[family_key]).is_relative_to(isolation.cli_home_root())
        assert Path(seen["HOME"]).is_relative_to(isolation.cli_home_root())
        assert seen[family_key] != seen["HOME"]
        if sys.platform == "win32":
            assert seen["USERPROFILE"] == seen["HOME"]
            assert seen["HOMEDRIVE"] + seen["HOMEPATH"] == seen["HOME"]
        if family == "grok":
            assert seen["GROK_CLAUDE_MCPS_ENABLED"] == "false"
    else:
        assert Path(seen[family_key]) == sealed_home / "vendor"
        assert Path(seen["HOME"]) == sealed_home


async def test_progress_keeps_exact_chunks_and_joins_each_native_block(tmp_path, ws):
    seen: list[dict] = []
    res = await call(tmp_path, ws, {"turn": [
        {"think": "The "}, {"think": "user wants "}, {"think": "a file.\n"},
        {"tool": {"toolCallId": "t1", "title": "Write", "kind": "edit", "status": "pending"}},
        {"tool_update": {"toolCallId": "t1", "title": "Writing hello.txt",
                         "locations": [{"path": str(ws / "hello.txt")}]}},
        {"tool": {"toolCallId": "t2", "title": "Bash", "kind": "execute", "rawInput": {"command": "ls"}}},
        {"say": "All "}, {"say": "done.\nSecond line"}]}, on_progress=seen.append)
    assert res.ok
    thinking = [e for e in seen if e["kind"] == "think"]
    speech = [e for e in seen if e["kind"] == "say"]
    assert "".join(e["text"] for e in thinking) == "The user wants a file.\n"
    assert "".join(e["text"] for e in speech) == "All done.\nSecond line"
    for rows in (thinking, speech):
        assert len({e["block_id"] for e in rows}) == 1 and rows[-1]["block_done"] is True
        assert all(e["text_mode"] == "append" for e in rows)
    assert seen[0] == {"kind": "think", "text": "The ", "block_id": "think-1", "text_mode": "append", "block_done": False, "node": "n"}
    writes = [e for e in seen if e["kind"] == "write"]
    assert writes[0]["tool"] == "Write" and writes[0]["target"] == "" and writes[0]["tool_status"] == "pending"
    assert writes[1]["tool"] == "Writing hello.txt" and writes[1]["target"].endswith("hello.txt")
    (tool,) = [e for e in seen if e["kind"] == "tool"]
    assert {k: v for k, v in tool.items() if k not in {"detail", "action"}} == {
        "kind": "tool", "tool": "shell", "target": "ls", "desc": "Bash", "call_id": "t2", "node": "n"}
    assert tool["detail"]["rawInput"] == {"command": "ls"} and tool["action"]["command"] == "ls"


async def test_a_kind_that_arrives_late_corrects_the_progress_line(tmp_path, ws):
    seen: list[dict] = []
    target = str(ws / "hello.txt")
    res = await call(tmp_path, ws, {"turn": [
        {"tool": {"toolCallId": "c1", "title": "write", "rawInput": {"file_path": target}}},
        {"tool_update": {"toolCallId": "c1", "kind": "edit", "title": "Write"}},
        {"tool_update": {"toolCallId": "c1", "status": "completed"}},
        {"say": "ok\n"}]}, on_progress=seen.append)
    assert res.ok
    assert [(e["kind"], e.get("tool")) for e in seen if e["kind"] != "say"] == [("tool", "write"), ("write", "Write"), ("result", None)]
    assert {e.get("call_id") for e in seen if e["kind"] != "say"} == {"c1"} and seen[2]["ok"] is True


async def test_a_long_native_chunk_keeps_multiline_content_before_completion(tmp_path, ws):
    seen: list[dict] = []
    thought = "  Keep this indentation.\n\n" + "long words " * 80 + "\n  final line"
    speech = "  Exact answer\n\n" + "answer words " * 80
    res = await call(tmp_path, ws, {"turn": [{"think": thought}, {"say": speech}]}, on_progress=seen.append)
    assert res.ok
    for kind, expected in (("think", thought), ("say", speech)):
        rows = [e for e in seen if e["kind"] == kind]
        assert "".join(e["text"] for e in rows) == expected
        assert max(len(e["text"]) for e in rows) <= acp_cli._LINE_CAP
        assert rows[0]["block_done"] is False and rows[-1]["block_done"] is True
        assert len({e["block_id"] for e in rows}) == 1


async def test_execute_progress_uses_the_command_and_masks_its_sensitive_arguments(tmp_path, ws):
    seen: list[dict] = []
    res = await call(tmp_path, ws, {"turn": [
        {"tool": {"toolCallId": "cmd", "title": "Checking files", "kind": "execute", "status": "pending",
                  "rawInput": {"command": "gh issue view --token fixture"}}},
        {"tool_update": {"toolCallId": "cmd", "status": "in_progress"}},
        {"tool_update": {"toolCallId": "cmd", "status": "completed"}},
        {"say": "done"}]}, on_progress=seen.append)
    assert res.ok
    pending, running = [e for e in seen if e["kind"] == "tool"]
    assert pending["tool"] == "shell" and pending["desc"] == "Checking files"
    assert pending["target"] == "gh issue view --token <redacted>"
    assert pending["tool_status"] == "pending" and running["tool_status"] == "running"
    assert running["_display_only"] is True and not {"detail", "action"} & running.keys()
    assert [e["kind"] for e in seen if e.get("call_id") == "cmd"] == ["tool", "tool", "result"]


@pytest.mark.parametrize("kind", ["think", "say"])
def test_append_chunks_withhold_known_credentials_across_native_boundaries(kind):
    secret = "fixture-memory-sensitive"
    seen: list[dict] = []
    chunks = acp_cli._Lines(kind, seen.append, (secret,))
    prefix = secret[:12]
    chunks.add("Checking " + prefix)
    assert seen[0]["text"] == "Checking "
    chunks.add(secret[12:] + " safely\n")
    chunks.flush()
    assert "".join(e["text"] for e in seen) == "Checking <secret> safely\n"
    assert all(prefix not in e["text"] for e in seen)
    assert seen[-1]["block_done"] is True


async def test_each_call_ends_with_its_own_result(tmp_path, ws):
    """호출마다 상태가 `completed` · `failed` 가 되면 결과 하나(D533) — 글은 내용의 글 블록이고, 같은 상태가 다시 와도 한 번이다."""
    seen: list[dict] = []
    text = {"type": "content", "content": {"type": "text", "text": "a.txt\nb.txt"}}
    res = await call(tmp_path, ws, {"turn": [
        {"tool": {"toolCallId": "r1", "title": "List files", "kind": "read", "status": "pending"}},
        {"tool": {"toolCallId": "r2", "title": "Fetch", "kind": "fetch", "status": "pending"}},
        {"tool_update": {"toolCallId": "r2", "status": "failed", "content": [
            {"type": "content", "content": {"type": "text", "text": "HTTP 404"}}]}},
        {"tool_update": {"toolCallId": "r1", "status": "completed", "content": [text]}},
        {"tool_update": {"toolCallId": "r1", "status": "completed"}},
        {"say": "done\n"}]}, on_progress=seen.append)
    assert res.ok
    results = [{k: v for k, v in e.items() if k != "node"} for e in seen if e["kind"] == "result"]
    assert results == [{"kind": "result", "call_id": "r2", "ok": False, "text": "HTTP 404", "lines": 1},
                       {"kind": "result", "call_id": "r1", "ok": True, "text": "a.txt\nb.txt", "lines": 2}]


async def test_an_edit_with_a_diff_carries_its_line_counts_once(tmp_path, ws):
    seen: list[dict] = []
    target = str(ws / "a.py")
    diff = {"type": "diff", "path": target, "oldText": "x = 1\ny = 2\n", "newText": "x = 1\ny = 3\nz = 4\n"}
    res = await call(tmp_path, ws, {"turn": [
        {"tool": {"toolCallId": "e1", "title": "Edit a.py", "kind": "edit", "status": "pending", "content": [diff],
                  "locations": [{"path": target}]}},
        {"tool_update": {"toolCallId": "e1", "status": "completed", "content": [
            {"type": "content", "content": {"type": "text", "text": "Edited a.py"}}]}},
        {"tool": {"toolCallId": "e2", "title": "Write b.py", "kind": "edit", "status": "completed", "locations": [{"path": target}],
                  "content": [{"type": "diff", "path": target, "oldText": None, "newText": "one\ntwo\n"}]}},
        {"say": "ok\n"}]}, permission="full", on_progress=seen.append)
    assert res.ok
    writes = [(e["call_id"], e["added"], e["removed"]) for e in seen if e["kind"] == "write"]
    assert writes == [("e1", 2, 1), ("e2", 2, 0)], "결과 글이 diff 를 덮어써도 같은 호출을 다시 내지 않는다"
    assert [(e["call_id"], e["ok"]) for e in seen if e["kind"] == "result"] == [("e1", True), ("e2", True)]


async def test_a_diff_that_arrives_late_repaints_the_call_without_a_second_audit(tmp_path, ws):
    """경로 · 종류를 먼저 알린 편집의 diff 가 완료 갱신에 오면 줄 수만 다시 그린다 — 감사 칸(`detail` · `action`)은 처음 조각에만 있다."""
    seen: list[dict] = []
    target = str(ws / "a.py")
    diff = {"type": "diff", "path": target, "oldText": "x = 1\n", "newText": "x = 2\ny = 3\n"}
    res = await call(tmp_path, ws, {"turn": [
        {"tool": {"toolCallId": "e1", "title": "Edit a.py", "kind": "edit", "status": "pending", "locations": [{"path": target}]}},
        {"tool_update": {"toolCallId": "e1", "status": "completed", "content": [diff]}},
        {"say": "ok\n"}]}, permission="full", on_progress=seen.append)
    assert res.ok
    first, repaint = [e for e in seen if e["kind"] == "write"]
    assert first["action"] and first["detail"] and "added" not in first and "_display_only" not in first
    assert (repaint["call_id"], repaint["added"], repaint["removed"], repaint["_display_only"]) == ("e1", 2, 1, True)
    assert not {"detail", "action"} & set(repaint), "같은 편집을 감사에 두 번 싣지 않는다"


async def test_a_title_that_comes_to_say_more_repaints_the_call_without_a_second_audit(tmp_path, ws):
    """찾는 글이나 맡긴 일은 인자에서 읽는다. 뒤늦게 온 제목이 같은 것을 말해도 호출은 하나다. 명령이었다는 것을 뒤늦게 알면 그 명령을 다시 적는다."""
    seen: list[dict] = []
    res = await call(tmp_path, ws, {"turn": [
        {"tool": {"toolCallId": "g1", "title": "grep", "kind": "search", "status": "pending", "rawInput": {"pattern": "needle"}}},
        {"tool_update": {"toolCallId": "g1", "title": "grep needle", "status": "in_progress"}},
        {"tool": {"toolCallId": "t1", "title": "Task", "kind": "other", "status": "pending", "rawInput": {"description": "look around"}}},
        {"tool_update": {"toolCallId": "t1", "title": "Task: look around", "status": "in_progress"}},
        {"tool": {"toolCallId": "x1", "title": "List", "status": "pending", "rawInput": {"command": "ls -a"}}},
        {"tool_update": {"toolCallId": "x1", "kind": "execute", "status": "in_progress"}},
        {"say": "ok\n"}]}, permission="full", on_progress=seen.append)
    assert res.ok
    tools = [event for event in seen if event["kind"] == "tool"]
    assert [(event["call_id"], event["target"]) for event in tools if "detail" in event] == [("g1", "needle"), ("t1", "look around"), ("x1", ""), ("x1", "ls -a")]
    assert [event["call_id"] for event in tools if event.get("_display_only")] == ["g1", "t1"]


async def test_a_program_that_says_it_is_nablas_own_harness_gets_no_prompt(tmp_path, ws):
    """제 스크립트로 띄운 하네스는 행의 글로는 모른다. 스스로 이름을 말하면 세션을 열기 전에 멈춘다 - 권한과 비용이 걸리지 않은 채다."""
    res = await call(tmp_path, ws, {"initialize": {"agentInfo": {"name": "deepseek-harness-acp", "version": "0.3.0"}}, "turn": [{"say": "PONG\n"}]})
    assert (res.ok, res.text) == (False, "")
    assert res.error == "Teams and routines run DeepSeek only as Nabla's own DeepSeek model. Choose that one for this agent."
    assert [row["method"] for row in received(tmp_path) if "method" in row] == ["initialize"]


async def test_a_progress_callback_that_throws_does_not_kill_the_call(tmp_path, ws):
    def boom(_event):
        raise RuntimeError("display is gone")

    res = await call(tmp_path, ws, {"turn": [{"say": "PONG\n"}]}, on_progress=boom)
    assert res.ok and res.text == "PONG"


# ── 승인: 규칙 ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("permission,kind,where,allowed", [
    ("full", "execute", None, True), ("full", "other", None, True), ("full", "edit", "outside", True),
    ("edits", "read", "outside", True), ("edits", "search", None, True), ("edits", "fetch", None, True),
    ("edits", "think", None, True),
    ("edits", "edit", "inside", True), ("edits", "delete", "inside", True), ("edits", "move", "inside", True),
    ("edits", "edit", "relative", True), ("edits", "edit", "artifacts", True),
    ("edits", "edit", "outside", False), ("edits", "edit", "escape", False), ("edits", "edit", None, False),
    ("edits", "execute", None, False), ("edits", "other", None, False), ("edits", "switch_mode", None, False),
    ("edits", None, "inside", False),
    ("plan", "read", None, True), ("plan", "search", None, True), ("plan", "fetch", None, True),
    ("plan", "edit", "inside", False), ("plan", "execute", None, False), ("plan", "other", None, False),
    ("plan", "switch_mode", None, False), ("plan", None, None, False),
])
def test_the_rule_reads_the_kind_and_the_path(tmp_path, permission, kind, where, allowed):
    ws, artifacts, outside = tmp_path / "ws", tmp_path / "artifacts", tmp_path / "elsewhere"
    for folder in (ws, artifacts, outside):
        folder.mkdir()
    path = {"inside": str(ws / "a.txt"), "relative": "sub/a.txt", "artifacts": str(artifacts / "a.txt"),
            "outside": str(outside / "a.txt"), "escape": "../elsewhere/a.txt", None: None}[where]
    call_ = {"title": "Tool", **({"kind": kind} if kind else {}), **({"locations": [{"path": path}]} if path else {})}
    assert decide(permission, call_, [ws.resolve(), artifacts.resolve()])[0] is allowed


@pytest.mark.parametrize("path", ["~/a.txt", "~", " /etc/a.txt", "a.txt ", '"/etc/a.txt"', "'a.txt'", "`a.txt`", "file:///etc/a.txt"])
def test_a_path_that_is_not_written_plainly_is_refused(tmp_path, path):
    """grok 은 `~` 를 홈으로 펴고 앞의 빈칸과 따옴표를 떼고 쓴다(D862, 세 판 실측). 글자 그대로 읽으면 모두 작업 폴더 안의 이름이라 밖에 쓰는 것을 허락했다."""
    allowed, why = decide("edits", {"kind": "edit", "locations": [{"path": path}]}, [tmp_path.resolve()])
    assert not allowed and "not written plainly" in why
    assert decide("full", {"kind": "edit", "locations": [{"path": path}]}, [tmp_path.resolve()])[0]


@pytest.mark.parametrize("version,permission,starts", [
    ("1.0.13", "plan", False), ("1.0.13", "edits", False), ("1.0.13", "full", True),
    ("1.0.116", "plan", True), ("2.0.25", "edits", True), (None, "plan", False), (None, "full", True)])
async def test_a_limited_grok_node_needs_a_version_that_keeps_the_limits(tmp_path, ws, monkeypatch, version, permission, starts):
    """1.0.13 의 `agent stdio` 는 거절 규칙을 받기만 하고 무시했다 - plan 이 묻지 않고 작업 폴더 밖에 폴더를 만들었다(D862). 판을 모르면 옛 판이다."""
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "person"))
    monkeypatch.setattr(acp_cli, "_grok_limits", lambda permission, alone: [])          # 가짜 에이전트는 파이썬이라 grok 의 플래그를 받지 못한다
    about = {"agentInfo": {"name": "grok"}, **({"_meta": {"agentVersion": version}} if version else {})}
    res = await call(tmp_path, ws, {"initialize": about, "turn": [{"say": "PONG"}]}, permission=permission, acp={"family": "grok"})
    assert res.ok is starts, res.error
    if not starts:
        assert f"cannot keep an agent to '{permission}'" in res.error and "Update Grok Build" in res.error and res.retryable is False
        assert not sent(tmp_path, "session/new") and not sent(tmp_path, "session/prompt")


@pytest.mark.parametrize("call_,expected", [
    ({"locations": [{"path": "C:/w/a.txt", "line": 3}]}, ["C:/w/a.txt"]),
    ({"rawInput": {"file_path": "b.txt", "content": "x"}}, ["b.txt"]),
    ({"content": [{"type": "content", "content": {"type": "text", "text": '{"path": "hello.txt", "content": "hi"}'}}]},
     ["hello.txt"]),
    ({"content": [{"type": "content", "content": {"type": "text", "text": '{"path": "hel'}}]}, []),   # 아직 덜 온 인자
    # hermes 0.20.2 의 승인 요청 — diff 블록과 한 겹 안의 인자
    ({"content": [{"type": "diff", "path": "hello.txt", "newText": "hi"}],
      "rawInput": {"tool": "write_file", "arguments": {"path": "other.txt", "content": "hi"}}}, ["hello.txt"]),
    ({"rawInput": {"tool": "write_file", "arguments": {"path": "hello.txt", "content": "hi"}}}, ["hello.txt"]),
    ({"rawInput": {"a": {"b": {"path": "too-deep.txt"}}}}, []),
    ({"content": [{"type": "diff", "newText": "y"}]}, []),
    ({"title": "Bash"}, []),
    ({"locations": [], "rawInput": "echo hi"}, []),
])
def test_the_path_is_read_from_wherever_the_agent_put_it(call_, expected):
    assert paths_of(call_) == expected


def test_an_absolute_path_in_the_title_counts(tmp_path):
    target = str((tmp_path / "hello.txt").resolve())
    assert paths_of({"title": f"Write `{target}`"}) == [target]
    assert paths_of({"title": f"Approve edit: {target}"}) == [target]
    assert paths_of({"title": "Write `hello.txt`"}) == [], "상대 경로처럼 보이는 제목은 경로로 읽지 않는다"
    assert paths_of({"title": "note: see the docs"}) == []


# ── 승인: 주고받기 ─────────────────────────────────────────────────────
def asking(ws: Path, call_: dict, *, options=None) -> dict:
    ask = {**call_, **({"options": options} if options else {})}
    return {"turn": [{"ask": ask, "allowed": [write_step(ws), {"say": "DONE"}],
                      "rejected": [{"say": "I could not write the file."}],
                      "cancelled": [{"say": "The request was cancelled."}]}]}


async def test_a_refused_write_is_not_run(tmp_path, ws):
    res = await call(tmp_path, ws, asking(ws, {"toolCallId": "t1", "title": "Write", "kind": "edit",
                                               "locations": [{"path": str(ws / "hello.txt")}]}), permission="plan")
    assert res.ok and res.text == "I could not write the file."
    assert not (ws / "hello.txt").exists()
    assert res.native["permission_denials"] == [{"tool": "Write"}]
    assert res.native["acp"]["permission_requests"] == 1
    answers = [row["permission_answer"] for row in received(tmp_path) if "permission_answer" in row]
    assert answers == [{"outcome": "selected", "optionId": "no"}], "에이전트의 요청 id 0 에 답이 갔다"


@pytest.mark.parametrize("permission,where,written", [
    ("edits", "inside", True), ("edits", "outside", False), ("full", "outside", True), ("plan", "inside", False)])
async def test_an_edit_is_allowed_inside_the_workspace_only(tmp_path, ws, permission, where, written):
    target = (ws if where == "inside" else tmp_path) / "hello.txt"
    scenario = {"turn": [{"ask": {"toolCallId": "t1", "title": "Write", "kind": "edit",
                                  "locations": [{"path": str(target)}]},
                          "allowed": [{"write": {"path": str(target), "text": "hi"}}, {"say": "DONE"}],
                          "rejected": [{"say": "refused"}]}]}
    res = await call(tmp_path, ws, scenario, permission=permission)
    assert res.ok and target.exists() is written
    assert ("permission_denials" in res.native) is (not written)


async def test_the_kind_and_the_arguments_come_from_earlier_updates(tmp_path, ws):
    """kimi 의 모양 — 승인 요청에는 id·제목·안내 글뿐이고, kind 는 앞선 `tool_call` 에, 경로는 흘러온 인자 글에 있다."""
    streamed = [{"tool_update": {"toolCallId": "t1", "status": "in_progress", "content": [
        {"type": "content", "content": {"type": "text", "text": text}}]}}
        for text in ('{"path": "', '{"path": "hello.txt", "content": "hi"}')]
    scenario = {"turn": [
        {"tool": {"toolCallId": "t1", "title": "Write", "kind": "edit", "status": "pending"}}, *streamed,
        {"ask": {"toolCallId": "t1", "title": "Write", "content": [
            {"type": "content", "content": {"type": "text", "text": "Requesting approval to Writing hello.txt"}}]},
         "allowed": [write_step(ws), {"say": "DONE"}], "rejected": [{"say": "refused"}]}]}
    res = await call(tmp_path, ws, scenario, permission="edits")
    assert res.ok and res.text == "DONE" and (ws / "hello.txt").read_text(encoding="utf-8") == "hi"


async def test_an_approval_with_its_own_id_carries_its_own_facts(tmp_path, ws):
    """hermes 의 모양 — 승인 요청의 id 가 도구 호출의 id 와 다르고, 경로는 diff 블록과 한 겹 안의 인자에 있다."""
    scenario = {"turn": [
        {"tool": {"toolCallId": "tc-1", "title": "write: hello.txt", "kind": "edit", "locations": []}},
        {"ask": {"toolCallId": "edit-approval-1", "title": "Approve edit: hello.txt", "kind": "edit", "status": "pending",
                 "content": [{"type": "diff", "path": "hello.txt", "newText": "hi"}],
                 "rawInput": {"tool": "write_file", "arguments": {"path": "hello.txt", "content": "hi"}}},
         "allowed": [write_step(ws), {"say": "DONE"}], "rejected": [{"say": "refused"}]}]}
    res = await call(tmp_path, ws, scenario, permission="edits")
    assert res.ok and res.text == "DONE" and (ws / "hello.txt").exists()


async def test_a_refusal_that_ends_the_turn_says_what_was_refused(tmp_path, ws):
    """grok 의 모양 — 거절하면 턴을 `cancelled` 로 닫는다. 도구의 kind 는 첫 알림이 아니라 다음 알림에 온다."""
    target = str(ws / "hello.txt")
    res = await call(tmp_path, ws, {"turn": [
        {"say": "I'll create the file."},
        {"tool": {"toolCallId": "c1", "title": "write", "rawInput": {"file_path": target, "content": "hi"}}},
        {"tool_update": {"toolCallId": "c1", "kind": "edit", "title": f"Write `{target}`",
                         "locations": [{"path": target}]}},
        {"ask": {"toolCallId": "c1", "kind": "edit", "title": f"Write `{target}`"},
         "rejected": [{"tool_update": {"toolCallId": "c1", "status": "failed"}}]}],
        "stop": {"stopReason": "cancelled", "_meta": {"cancellationCategory": "PermissionRejected"}}},
        permission="plan")
    assert not res.ok and res.text == ""
    # 임시 폴더의 경로 길이는 기계마다 다르다(Windows CI 러너는 길다) — 앞과 끝으로 본다
    assert res.error.startswith("acp: the agent stopped when 'Write `")
    assert res.error.endswith("hello.txt`' was refused (permission 'plan')")
    assert res.native["acp"]["tool_calls"] == {"edit": 1}, "종류는 알림이 다 온 뒤의 것으로 센다"


def test_a_long_title_is_shortened_in_the_middle():
    """도구의 제목과 경로는 끝에 파일 이름이 있다 — 앞만 남기면 무엇이 거절됐는지가 잘린다."""
    from backend.executor.adapters.acp_cli import _clip

    title = "Write `C:\\" + "a-long-folder-name\\" * 10 + "hello.txt`"
    short = _clip(title, 120)
    assert len(short) == 120 and "…" in short
    assert short.startswith("Write `C:\\a-long-folder-name\\") and short.endswith("\\hello.txt`")
    assert _clip("Write `a.txt`", 120) == "Write `a.txt`"
    assert _clip("x" * 120, 120) == "x" * 120 and len(_clip("x" * 121, 120)) == 120
    assert _clip("", 120) == ""


async def test_a_refusal_of_a_long_path_still_names_the_file(tmp_path, ws):
    target = str(ws / ("d" * 60) / ("e" * 60) / "hello.txt")       # 어느 기계에서나 상한(120자)보다 길다
    seen: list[dict] = []
    res = await call(tmp_path, ws, {"turn": [
        {"tool": {"toolCallId": "c1", "kind": "edit", "title": f"Write `{target}`", "locations": [{"path": target}]}},
        {"ask": {"toolCallId": "c1", "kind": "edit", "title": f"Write `{target}`"},
         "rejected": [{"tool_update": {"toolCallId": "c1", "status": "failed"}}]}],
        "stop": {"stopReason": "cancelled"}}, permission="plan", on_progress=seen.append)
    assert not res.ok and res.error.endswith("hello.txt`' was refused (permission 'plan')")
    (denied,) = res.native["permission_denials"]
    assert len(denied["tool"]) == 120 and denied["tool"].startswith("Write `") and denied["tool"].endswith("hello.txt`")
    shown = [e for e in seen if e.get("kind") == "write"]
    assert shown and len(shown[0]["target"]) == 120 and shown[0]["target"].endswith("hello.txt")
    assert not (ws / ("d" * 60)).exists(), "거절된 편집은 폴더도 만들지 않았다"


async def test_a_tool_nobody_described_is_refused_unless_full(tmp_path, ws):
    scenario = asking(ws, {"toolCallId": "t9", "title": "mcp__fusion__export"})
    assert (await call(tmp_path, ws, scenario, permission="edits")).text == "I could not write the file."
    assert (await call(tmp_path, ws, scenario, permission="full")).text == "DONE"


async def test_once_is_chosen_even_when_always_comes_first(tmp_path, ws):
    res = await call(tmp_path, ws, asking(ws, {"toolCallId": "t1", "title": "Bash", "kind": "execute"},
                                          options=ASK_OPTIONS), permission="full")
    assert res.ok and res.text == "DONE"
    answers = [row["permission_answer"] for row in received(tmp_path) if "permission_answer" in row]
    assert answers == [{"outcome": "selected", "optionId": "yes"}], "'항상' 을 고르면 다음 호출이 규칙을 비껴 간다"


async def test_a_request_without_a_fitting_option_is_cancelled(tmp_path, ws):
    only_allow = [{"optionId": "yes", "name": "Proceed", "kind": "allow_once"}]
    res = await call(tmp_path, ws, asking(ws, {"toolCallId": "t1", "title": "Bash", "kind": "execute"},
                                          options=only_allow), permission="plan")
    assert res.ok and res.text == "The request was cancelled."
    answers = [row["permission_answer"] for row in received(tmp_path) if "permission_answer" in row]
    assert answers == [{"outcome": "cancelled"}]


async def test_an_agent_that_keeps_asking_is_stopped(tmp_path, ws):
    """kimi 의 plan 모드가 plan 종료 승인을 상한 시간까지 되물었다 — 같은 도구를 거듭 거절당하면 턴을 끊는다."""
    started = time.time()
    res = await call(tmp_path, ws, {"turn": [{"ask_again": {"toolCallId": "t1", "title": "ExitPlanMode", "kind": "other",
                                                          "options": ASK_OPTIONS}, "limit": 40},
                                             {"say": "never reached"}]}, permission="plan")
    assert not res.ok and res.text == ""
    assert "kept asking for 'ExitPlanMode'" in res.error and "permission 'plan'" in res.error
    assert res.native["acp"]["permission_requests"] == acp_cli.REFUSAL_LIMIT + 1
    assert len(res.native["permission_denials"]) == acp_cli.REFUSAL_LIMIT + 1
    assert sent(tmp_path, "session/cancel") == [{"sessionId": "sess-1"}]
    assert time.time() - started < 20


async def test_requests_the_client_never_offered_get_method_not_found(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [
        {"call": {"method": "fs/read_text_file", "params": {"sessionId": "sess-1", "path": "C:/secret.txt"}}},
        {"call": {"method": "terminal/create", "params": {"sessionId": "sess-1", "command": "whoami"}}},
        {"say": "ok"}]}, permission="full")
    assert res.ok
    answers = [row["call_answer"] for row in received(tmp_path) if "call_answer" in row]
    assert [a["error"]["code"] for a in answers] == [-32601, -32601]


# ── 세션 설정 ──────────────────────────────────────────────────────────
KIMI_LIKE = {"session": {
    "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"},
                                                             {"id": "plan", "name": "Plan"}]},
    "configOptions": [
        {"type": "select", "id": "model", "name": "Model", "category": "model", "currentValue": "k3",
         "options": [{"value": "k3", "name": "K3"}, {"value": "k2", "name": "K2"}]},
        {"type": "select", "id": "thinking", "name": "Thinking", "category": "thought_level", "currentValue": "high",
         "options": [{"group": "levels", "name": "Levels", "options": [{"value": "low", "name": "Low"},
                                                                       {"value": "high", "name": "High"}]}]}]},
    "turn": [{"say": "ok"}]}
HERMES_LIKE = {"session": {
    "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"},
                                                             {"id": "accept_edits", "name": "Accept Edits"}]},
    "models": {"currentModelId": "anthropic:opus", "availableModels": [{"modelId": "anthropic:opus", "name": "Opus"},
                                                                     {"modelId": "anthropic:sonnet", "name": "Sonnet"}]}},
    "turn": [{"say": "ok"}]}
OPENCODE_LIKE = {"session": {"configOptions": [
    {"type": "select", "id": "mode", "name": "Session Mode", "category": "mode", "currentValue": "build",
     "options": [{"value": "build", "name": "build"}, {"value": "plan", "name": "plan"}]}]},
    "turn": [{"say": "ok"}]}


def dials(tmp_path: Path) -> list[tuple]:
    rows = []
    for row in received(tmp_path):
        if row.get("method") in ("session/set_mode", "session/set_model", "session/set_config_option"):
            params = {k: v for k, v in row["params"].items() if k != "sessionId"}
            rows.append((row["method"].split("/")[1], params))
    return rows


async def test_the_dials_go_the_way_the_agent_offers_them(tmp_path, ws):
    res = await call(tmp_path, ws, KIMI_LIKE, permission="plan", acp={"modes": {"plan": "plan"}},
                     node={"model": {"id": "fake-acp", "submodel": "k2"}, "effort": "low"})
    assert res.ok, res.error
    assert dials(tmp_path) == [("set_mode", {"modeId": "plan"}),
                               ("set_config_option", {"configId": "model", "value": "k2"}),
                               ("set_config_option", {"configId": "thinking", "value": "low"})]
    assert res.native["acp"]["mode"] == "plan"


async def test_a_mode_can_be_a_config_option(tmp_path, ws):
    res = await call(tmp_path, ws, OPENCODE_LIKE, permission="plan", acp={"modes": {"plan": "plan"}})
    assert res.ok and dials(tmp_path) == [("set_config_option", {"configId": "mode", "value": "plan"})]


async def test_config_option_falls_back_to_id_and_refreshes_thought_level_after_model_switch(tmp_path, ws):
    """`agy acp` 처럼 `category` 없이 `id: "model"` 로 모델을 광고하고, 모델 전환 응답의 `configOptions` 로 새 `thought_level` 목록을 돌려주는 경우(D682)."""
    scenario = {
        "session": {"configOptions": [
            {"type": "select", "id": "model", "name": "Model", "currentValue": "gemini-3.8-flash",
             "options": [{"value": "gemini-3.8-flash", "name": "Flash"},
                         {"value": "gemini-4-neon", "name": "Neon"}]},
            {"type": "select", "id": "thinking", "name": "Thinking", "category": "thought_level", "currentValue": "low",
             "options": [{"value": "low", "name": "Low"}, {"value": "medium", "name": "Medium"}]},
        ]},
        "set_option_replies": {
            "model=gemini-4-neon": {"configOptions": [
                {"type": "select", "id": "model", "name": "Model", "currentValue": "gemini-4-neon",
                 "options": [{"value": "gemini-3.8-flash", "name": "Flash"},
                             {"value": "gemini-4-neon", "name": "Neon"}]},
                {"type": "select", "id": "thinking", "name": "Thinking", "category": "thought_level",
                 "currentValue": "medium",
                 "options": [{"value": "low", "name": "Low"}, {"value": "medium", "name": "Medium"},
                             {"value": "max", "name": "Max"}]},
            ]},
        },
        "turn": [{"say": "ok"}],
    }
    res = await call(tmp_path, ws, scenario,
                     node={"model": {"id": "fake-acp", "submodel": "gemini-4-neon"}, "effort": "max"})
    assert res.ok, res.error
    assert dials(tmp_path) == [
        ("set_config_option", {"configId": "model", "value": "gemini-4-neon"}),
        ("set_config_option", {"configId": "thinking", "value": "max"}),
    ]


@pytest.mark.parametrize("bad_config_options", [123, True, "model", {"id": "model"}])
def test_config_option_ignores_non_list_config_options(bad_config_options):
    assert acp_cli._config_option({"configOptions": bad_config_options}, "model") is None


@pytest.mark.parametrize("bad_option", [
    {"id": 123, "category": "model", "options": [{"value": "m1"}]},
    {"id": True, "category": "model", "options": [{"value": "m1"}]},
    {"id": "", "category": "model", "options": [{"value": "m1"}]},
    {"id": "model", "category": False, "options": [{"value": "m1"}]},
    {"id": "model", "category": 0, "options": [{"value": "m1"}]},
    {"id": "model", "category": [], "options": [{"value": "m1"}]},
    "not-a-dict",
])
def test_config_option_rejects_non_string_id_and_non_empty_falsy_category(bad_option):
    assert acp_cli._config_option({"configOptions": [bad_option]}, "model") is None


def test_config_option_accepts_none_or_empty_category_for_id_fallback():
    opt_none = {"id": "model", "options": [{"value": "m1"}]}
    opt_empty = {"id": "model", "category": "", "options": [{"value": "m1"}]}
    assert acp_cli._config_option({"configOptions": [opt_none]}, "model") == opt_none
    assert acp_cli._config_option({"configOptions": [opt_empty]}, "model") == opt_empty


async def test_set_option_guards_non_list_items_and_filters_refreshed_config_options():
    calls = []

    async def fake_ask(what, method, params, timeout):
        calls.append((method, params))
        if method == "session/set_config_option":
            return {"configOptions": [
                "garbage",
                {"id": 123, "category": "thought_level"},
                {"id": "thinking", "category": "thought_level", "currentValue": "low",
                 "options": [{"value": "low"}, {"value": "max"}]},
            ]}
        if method == "session/set_model":
            return {"configOptions": [
                None,
                {"id": True, "category": "thought_level"},
                {"id": "effort", "category": "thought_level", "currentValue": "low",
                 "options": [{"value": "high"}]},
            ]}
        return {}

    # Non-list configOptions + non-list availableModels/availableModes must not crash with TypeError.
    malformed = {"configOptions": 123, "models": {"currentModelId": "a", "availableModels": True}}
    err = await acp_cli._set_option(fake_ask, malformed, "s1", "model", "b", "model")
    assert err == "acp: model 'b' is not offered by the agent"
    malformed_modes = {"configOptions": True, "modes": {"currentModeId": "default", "availableModes": 123}}
    err = await acp_cli._set_option(fake_ask, malformed_modes, "s1", "mode", "plan", "mode")
    assert err == "acp: mode 'plan' is not offered by the agent"

    # Refresh on session/set_config_option filters invalid entries out of session["configOptions"].
    session = {"configOptions": [
        {"id": 123, "category": "model", "options": [{"value": "m2"}]},
        {"id": "model", "currentValue": "m1", "options": [{"value": "m1"}, {"value": "m2"}]},
    ]}
    assert await acp_cli._set_option(fake_ask, session, "s1", "model", "m2", "model") is None
    assert session["configOptions"] == [
        {"id": "thinking", "category": "thought_level", "currentValue": "low",
         "options": [{"value": "low"}, {"value": "max"}]},
    ]

    # Refresh on session/set_model also filters invalid entries out of session["configOptions"].
    legacy_session = {"models": {"currentModelId": "a", "availableModels": [{"modelId": "a"}, {"modelId": "b"}]}}
    assert await acp_cli._set_option(fake_ask, legacy_session, "s1", "model", "b", "model") is None
    assert legacy_session["configOptions"] == [
        {"id": "effort", "category": "thought_level", "currentValue": "low",
         "options": [{"value": "high"}]},
    ]

    # Completely malformed non-empty refresh list does not clobber valid existing configOptions.
    acp_cli._refresh_config_options(legacy_session, {"configOptions": ["junk", {"id": 123}]})
    assert len(legacy_session["configOptions"]) == 1
    assert calls == [
        ("session/set_config_option", {"sessionId": "s1", "configId": "model", "value": "m2"}),
        ("session/set_model", {"sessionId": "s1", "modelId": "b"}),
    ]


async def test_a_model_list_without_options_uses_set_model(tmp_path, ws):
    res = await call(tmp_path, ws, HERMES_LIKE, node={"model": {"id": "fake-acp", "submodel": "anthropic:sonnet"}})
    assert res.ok and dials(tmp_path) == [("set_model", {"modelId": "anthropic:sonnet"})]


async def test_what_is_already_set_is_not_sent_again(tmp_path, ws):
    res = await call(tmp_path, ws, KIMI_LIKE, permission="edits", acp={"modes": {"edits": "default"}},
                     node={"model": {"id": "fake-acp", "submodel": "k3"}, "effort": "high"})
    assert res.ok and dials(tmp_path) == []


@pytest.mark.parametrize("scenario,node,acp,needle", [
    (HERMES_LIKE, {"model": {"id": "fake-acp", "submodel": "gpt-9"}}, {}, "model 'gpt-9' is not offered"),
    (KIMI_LIKE, {"model": {"id": "fake-acp", "submodel": "k9"}}, {}, "model 'k9' is not offered"),
    (HERMES_LIKE, {}, {"modes": {"full": "yolo"}}, "mode 'yolo' is not offered"),
    (HERMES_LIKE, {"effort": "high"}, {}, "reasoning effort 'high' is not offered"),
    (KIMI_LIKE, {"effort": "max"}, {}, "reasoning effort 'max' is not offered"),
])
async def test_a_value_the_agent_does_not_offer_fails_the_call(tmp_path, ws, scenario, node, acp, needle):
    """hermes 는 모르는 모델·모드 이름에도 빈 성공으로 답했다 — 받아들여졌다고 먹은 것이 아니다. 목록과 먼저 대조한다."""
    res = await call(tmp_path, ws, scenario, node=node, acp=acp)
    assert not res.ok and needle in res.error
    assert dials(tmp_path) == [] and sent(tmp_path, "session/prompt") == [], "프롬프트를 보내기 전에 멈춘다"


async def test_argv_groups_carry_the_model_and_the_effort(tmp_path, ws):
    adapter = AcpCLIAdapter({**entry(tmp_path, HERMES_LIKE), "cli_model": "grok-4.7"})
    scenario_args = adapter.spec["args"]
    adapter.spec = {"args": [*scenario_args, ["-m", "{model}"], ["--reasoning-effort", "{effort}"]]}
    res = await adapter.call("QUESTION", {"id": "n", "effort": "low"}, ws, timeout=30)
    assert res.ok, res.error
    assert dials(tmp_path) == [], "argv 로 간 값은 세션 설정으로 다시 보내지 않는다"
    assert acp_cli._argv(adapter.spec["args"], {"model": "grok-4.7", "effort": None, "emptydir": None})[-2:] == [
        "-m", "grok-4.7"]
    assert acp_cli._argv(["agent", ["-m", "{model}"], "stdio"], {"model": None}) == ["agent", "stdio"]
    assert acp_cli._argv(["--skills-dir", "{emptydir}", "acp"], {"emptydir": None}) is None
    assert acp_cli._argv(["-m", "{model}"], {"model": "{effort}", "effort": "x"}) == ["-m", "{effort}"]


@pytest.mark.parametrize("node,expected", [
    ({"harness_mode": "inherit"}, []),                                                  # 자기 설정 그대로
    ({"harness_mode": "inherit", "model": {"id": "fake-acp", "submodel": "k2"}},
     [("set_config_option", {"configId": "model", "value": "k2"})]),
    ({}, [("set_config_option", {"configId": "model", "value": "k2"})]),                 # 격리 — 카탈로그 기본
])
async def test_the_catalog_default_is_sent_only_when_isolated(tmp_path, ws, node, expected):
    adapter = AcpCLIAdapter({**entry(tmp_path, KIMI_LIKE), "cli_model": "k2"})
    res = await adapter.call("QUESTION", {"id": "n", **node}, ws, timeout=30)
    assert res.ok and dials(tmp_path) == expected


async def test_the_session_meta_follows_the_permission(tmp_path, ws):
    meta = {"full": {"yoloMode": True}, "edits": {"yoloMode": False, "autoMode": False}}
    res = await call(tmp_path, ws, {"turn": [{"say": "ok"}]}, permission="edits", acp={"new_meta": meta})
    assert res.ok and sent(tmp_path, "session/new")[0]["_meta"] == {"yoloMode": False, "autoMode": False}


# ── 세션 다시 열기 ─────────────────────────────────────────────────────
async def test_a_session_is_reopened_by_id(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [{"say": "ALBATROSS"}]}, resume_token="sess-9",
                     node={"memory": "session"})
    assert res.ok and res.text == "ALBATROSS" and res.session_token == "sess-9"
    assert sent(tmp_path, "session/new") == []
    (resumed,) = sent(tmp_path, "session/resume")
    assert resumed["sessionId"] == "sess-9" and Path(resumed["cwd"]) == ws.resolve()
    assert sent(tmp_path, "session/prompt")[0]["sessionId"] == "sess-9"


async def test_a_token_is_ignored_when_the_node_keeps_no_memory(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [{"say": "ok"}]}, resume_token="sess-9")
    assert res.ok and res.session_token == "sess-1" and sent(tmp_path, "session/resume") == []


async def test_replayed_history_is_not_the_answer(tmp_path, ws):
    old = [{"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "old question"}},
           {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "OLD ANSWER"}},
           {"sessionUpdate": "tool_call", "toolCallId": "old", "title": "Write", "kind": "edit"}]
    seen: list[dict] = []
    res = await call(tmp_path, ws, {
        "initialize": {"agentCapabilities": {"loadSession": True, "sessionCapabilities": {}}},
        "replay": old, "turn": [{"say": "NEW"}]}, resume_token="sess-9", node={"memory": "session"},
        on_progress=seen.append)
    assert res.ok and res.text == "NEW"
    assert len(sent(tmp_path, "session/load")) == 1 and sent(tmp_path, "session/resume") == []
    assert "tool_calls" not in res.native["acp"] and "".join(e["text"] for e in seen) == "NEW"
    assert seen[-1]["block_done"] is True


async def test_an_agent_that_cannot_reopen_sessions_says_so(tmp_path, ws):
    res = await call(tmp_path, ws, {"initialize": {"agentCapabilities": {"loadSession": False}},
                                    "turn": [{"say": "ok"}]}, resume_token="sess-9", node={"memory": "session"})
    assert not res.ok and "cannot reopen a session" in res.error
    assert sent(tmp_path, "session/new") == [], "새 대화로 조용히 넘어가지 않는다"


async def test_a_session_the_agent_lost_is_a_failure(tmp_path, ws):
    res = await call(tmp_path, ws, {"errors": {"session/resume": {"code": -32002, "message": "Resource not found",
                                                                "data": "unknown session"}},
                                    "turn": [{"say": "ok"}]}, resume_token="gone", node={"memory": "session"})
    assert not res.ok and res.error == "acp: Resource not found — unknown session (code -32002)"


# ── 사용량 ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("usage,expected", [
    # opencode 1.18.31 — 입력이 캐시를 뺀 값이고 생각이 출력과 따로다
    ({"inputTokens": 21184, "outputTokens": 1, "totalTokens": 23189, "thoughtTokens": 62, "cachedReadTokens": 1942},
     {"input": 23126, "output": 63, "total": 23189, "cached": 1942}),
    # hermes 0.20.2 — 입력이 캐시를 포함한다
    ({"cachedReadTokens": 45472, "inputTokens": 91087, "outputTokens": 353, "thoughtTokens": 0, "totalTokens": 91440},
     {"input": 91087, "output": 353, "total": 91440, "cached": 45472}),
    # grok 1.0.13 의 `_meta.usage` — 생각이 출력 안에 들어 있다
    ({"inputTokens": 17335, "outputTokens": 146, "totalTokens": 17481, "cachedReadTokens": 1280,
      "cacheCreationTokens": 0, "reasoningTokens": 145, "modelCalls": 1},
     {"input": 17335, "output": 146, "total": 17481, "cached": 1280, "requests": 1}),
    ({"inputTokens": 10, "outputTokens": 5, "totalTokens": 0}, {"input": 10, "output": 5, "total": 15}),
    ({"totalTokens": None, "inputTokens": "many"}, {}),
    (None, {}), ({}, {}),
])
def test_tokens_follow_the_shared_convention(usage, expected):
    assert tokens_of(usage) == expected


async def test_usage_comes_from_the_turn_or_the_declared_path(tmp_path, ws):
    usage = {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120}
    standard = await call(tmp_path, ws, {"turn": [{"say": "ok"}], "stop": {"usage": usage}})
    assert standard.tokens == {"input": 100, "output": 20, "total": 120} and standard.tokens_estimated is False
    vendor = {"turn": [{"say": "ok"}], "stop": {"_meta": {"inputTokens": 1, "usage": usage}}}
    assert (await call(tmp_path, ws, vendor)).tokens == {}
    assert (await call(tmp_path, ws, vendor, acp={"usage_path": "_meta.usage"})).tokens["total"] == 120


async def test_cost_and_tokens_of_a_reopened_session_are_not_trusted(tmp_path, ws):
    scenario = {"turn": [{"usage": {"used": 120, "size": 200000, "cost": {"amount": 0.25, "currency": "USD"}}},
                         {"say": "ok"}],
                "stop": {"usage": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120}}}
    fresh = await call(tmp_path, ws, scenario)
    assert fresh.cost_usd == 0.25 and "incomplete" not in fresh.tokens
    again = await call(tmp_path, ws, scenario, resume_token="sess-1", node={"memory": "session"})
    assert again.cost_usd is None, "세션 누계다 — 이 호출의 비용이 아니다"
    assert again.tokens["incomplete"] is True


@pytest.mark.parametrize("cost", [{"amount": 0, "currency": "USD"}, {"amount": 1.0, "currency": "EUR"}, None, 3])
async def test_a_cost_we_cannot_read_is_unknown(tmp_path, ws, cost):
    res = await call(tmp_path, ws, {"turn": [{"usage": {"used": 1, "size": 2, "cost": cost}}, {"say": "ok"}]})
    assert res.ok and res.cost_usd is None


# ── 실패 ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("stop,word", [
    ("max_tokens", "cut off at the token limit"), ("refusal", "refused to continue"),
    ("max_turn_requests", "request limit"), ("cancelled", "was cancelled"), ("paused", "ended as 'paused'"),
    ("", "ended as 'unknown'")])
async def test_only_end_turn_is_an_answer(tmp_path, ws, stop, word):
    res = await call(tmp_path, ws, {"turn": [{"say": "half of an ans"}], "stop": {"stopReason": stop}})
    assert not res.ok and res.text == "", "잘린 글을 답으로 나르지 않는다"
    assert res.error.startswith("acp: ") and word in res.error and f"stopReason={stop or 'unknown'}" in res.error
    assert res.native["acp"].get("stop_reason", "") == stop, "에이전트가 말하지 않은 것은 기록에 없다"


async def test_a_turn_without_words_is_a_failure(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [{"think": "hm"}, {"tool": {"toolCallId": "t1", "title": "Read",
                                                                     "kind": "read"}}, {"say": "  \n"}]})
    assert not res.ok and res.error == "acp: empty response"


async def test_an_agent_that_dies_mid_turn_is_a_failure(tmp_path, ws):
    res = await call(tmp_path, ws, {"turn": [{"say": "working"}, {"stderr": "fatal: stack buffer overrun\n"},
                                             {"exit": 3}]})
    assert not res.ok and res.text == ""
    assert "the agent exited before it answered (code 3)" in res.error and "stack buffer overrun" in res.error
    assert not is_no_retry_error(res.error), "다시 부르면 될 수 있는 실패다(kimi 2.1.1 이 한 번 그렇게 죽었다)"


async def test_a_command_that_is_not_an_acp_server_fails(tmp_path, ws):
    adapter = AcpCLIAdapter({"id": "x", "interface": "cli", "adapter": "acp", "command": PY,
                             "acp": {"args": ["-c", "print('usage: tool [options]')"]}})
    res = await adapter.call("QUESTION", {"id": "n"}, ws, timeout=30)
    assert not res.ok and "exited before it answered (code 0)" in res.error


@pytest.mark.parametrize("model_entry,needle", [
    ({"command": "nabla-no-such-agent-cli", "acp": {"args": ["acp"]}}, "acp: could not start"),
    ({"command": "", "acp": {"args": ["acp"]}}, "acp: no command specified"),
    ({"command": PY, "acp": {}}, "acp.args is missing"),
    ({"command": PY}, "acp.args is missing"),
    ({"command": PY, "acp": {"args": ["--skills-dir", "{model}", "acp"]}}, "needs a value this node does not set"),
])
async def test_a_declaration_that_cannot_start_fails_cleanly(ws, model_entry, needle):
    adapter = AcpCLIAdapter({"id": "x", "interface": "cli", "adapter": "acp", "cli_model": "agent-default",
                             **model_entry})
    res = await adapter.call("QUESTION", {"id": "n"}, ws, timeout=30)
    assert not res.ok and needle in res.error


async def test_not_being_logged_in_is_an_auth_failure(tmp_path, ws):
    res = await call(tmp_path, ws, {"errors": {"session/new": {"code": -32000, "message": "Authentication required"}}})
    assert not res.ok and is_auth_error(res.error) and is_no_retry_error(res.error)
    assert "log in to" in res.error


async def test_another_protocol_version_is_refused(tmp_path, ws):
    res = await call(tmp_path, ws, {"initialize": {"protocolVersion": 3}, "turn": [{"say": "ok"}]})
    assert not res.ok and "protocol version 3" in res.error and sent(tmp_path, "session/new") == []


async def test_running_out_of_time_stops_the_turn(tmp_path, ws, monkeypatch):
    # 기동·초기화 속도 대신 실제 턴의 준비 신호 뒤에 시간 초과를 주입한다.
    # 모듈 참조만 바꾸므로 ACP 전송과 이벤트 루프의 시계는 실제 시간을 유지한다.
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(acp_cli, "time", SimpleNamespace(time=lambda: clock.now))
    working = asyncio.Event()
    start = acp_cli.acp.AcpConnection.start

    async def start_then_expire(conn, method, params):
        waiter = await start(conn, method, params)
        if method == "session/prompt":
            await asyncio.wait_for(working.wait(), timeout=30)
            clock.now += 31
        return waiter

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "start", start_then_expire)

    def on_progress(event):
        if event.get("kind") == "say" and event.get("text") == "working\n":
            working.set()

    res = await call(tmp_path, ws, {"pidfile": str(tmp_path / "pid"), "turn": [{"say": "working\n"}, {"sleep": 60},
                                                                               {"say": "late"}]},
                     timeout=30, on_progress=on_progress)
    assert working.is_set()
    assert not res.ok and res.error == "timeout" and res.text == ""
    assert res.duration == 31
    assert sent(tmp_path, "session/cancel") == [{"sessionId": "sess-1"}]
    assert not _alive(int((tmp_path / "pid").read_text(encoding="utf-8")))


async def test_a_silent_agent_is_a_stall_not_a_timeout(tmp_path, ws, monkeypatch):
    monkeypatch.setattr(acp_cli, "HANDSHAKE_TIMEOUT", 0.6)
    res = await call(tmp_path, ws, {"pidfile": str(tmp_path / "pid"), "silent": ["initialize"]}, timeout=None)
    assert not res.ok and res.error == "acp: the agent did not answer 'initialize' within 0s"
    assert not _alive(int((tmp_path / "pid").read_text(encoding="utf-8")))


async def test_the_node_limit_wins_over_the_stage_limit(tmp_path, ws):
    res = await call(tmp_path, ws, {"silent": ["session/new"]}, timeout=1.0)
    assert not res.ok and res.error == "timeout"


async def test_a_stopped_run_stops_the_agent(tmp_path, ws):
    adapter = AcpCLIAdapter(entry(tmp_path, {"pidfile": str(tmp_path / "pid"),
                                             "turn": [{"say": "working"}, {"sleep": 60}]}))
    task = asyncio.ensure_future(adapter.call("QUESTION", {"id": "n"}, ws, timeout=None))
    for _ in range(200):
        if sent(tmp_path, "session/prompt"):
            break
        await asyncio.sleep(0.05)
    assert sent(tmp_path, "session/prompt"), "턴이 시작돼야 한다"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not _alive(int((tmp_path / "pid").read_text(encoding="utf-8")))


# ── 단계 타임아웃 · stdin.drain() · 취소 대기 회귀 (INT-1) ────────────────
_OVERFLOW_PAYLOAD = "X" * (256 * 1024)


async def _wait_for_file(path: Path, timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while not path.is_file():
        assert time.monotonic() < end, f"{path.name} did not appear"
        await asyncio.sleep(0.02)


async def test_acp_connection_request_times_out_when_stdin_drain_blocks(tmp_path, ws, monkeypatch):
    """입력을 읽지 않는 프로세스로 큰 요청을 보내 `stdin.drain()` 이 막혀도 `request(timeout=...)` 이 기한 내 실패한다."""
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(acp_cli.acp, "CLOSE_GRACE_S", 10.0)
    model_entry = entry(tmp_path, {"pidfile": str(pidfile), "never_read_stdin": True})
    conn = await acp_cli.acp.AcpConnection.open(
        [model_entry["command"], *model_entry["acp"]["args"]], cwd=ws, env=acp_cli.clean_env())
    try:
        await _wait_for_file(pidfile)
        started = time.monotonic()
        with pytest.raises(asyncio.TimeoutError):
            await conn.request("initialize", {"pad": _OVERFLOW_PAYLOAD}, timeout=0.3)
        elapsed = time.monotonic() - started
        assert elapsed < 4.0, f"request took too long to time out on blocked stdin.drain(): {elapsed:.2f}s"
        assert conn.write_broken is True
        assert conn._pending == {}
        assert not conn._write_lock.locked()
        with pytest.raises(acp_cli.acp.AcpClosed):
            await conn.notify("session/cancel", {"sessionId": "s1"}, timeout=0.3)
    finally:
        close_started = time.monotonic()
        await conn.close()
        assert time.monotonic() - close_started < 5.0, "write_broken 연결은 CLOSE_GRACE_S 를 기다리지 않고 바로 회수한다"
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_acp_connection_start_and_notify_time_out_when_stdin_drain_blocks(tmp_path, ws):
    """`start(timeout=...)` 과 `notify(timeout=...)` 모두 막힌 `stdin.drain()` 에서 기한 내 `TimeoutError` 로 끝난다."""
    for kind in ("start", "notify"):
        pidfile = tmp_path / f"pid-{kind}"
        model_entry = entry(tmp_path, {"pidfile": str(pidfile), "never_read_stdin": True})
        conn = await acp_cli.acp.AcpConnection.open(
            [model_entry["command"], *model_entry["acp"]["args"]], cwd=ws, env=acp_cli.clean_env())
        try:
            await _wait_for_file(pidfile)
            started = time.monotonic()
            with pytest.raises(asyncio.TimeoutError):
                if kind == "start":
                    await conn.start("session/prompt", {"pad": _OVERFLOW_PAYLOAD}, timeout=0.3)
                else:
                    await conn.notify("session/cancel", {"pad": _OVERFLOW_PAYLOAD}, timeout=0.3)
            assert time.monotonic() - started < 3.0
            assert conn.write_broken is True
            assert conn._pending == {}
        finally:
            await conn.close(kill=True)
        assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_acp_connection_request_shares_single_budget_across_send_and_reply(tmp_path, ws):
    """송신에 걸린 시간은 같은 요청 타임아웃에서 차감돼 총 대기가 두 배로 늘어나지 않는다."""
    pidfile = tmp_path / "pid"
    model_entry = entry(tmp_path, {"pidfile": str(pidfile), "silent": ["initialize"]})
    conn = await acp_cli.acp.AcpConnection.open(
        [model_entry["command"], *model_entry["acp"]["args"]], cwd=ws, env=acp_cli.clean_env())
    try:
        await _wait_for_file(pidfile)
        real_drain = conn._proc.stdin.drain

        async def slow_drain():
            await asyncio.sleep(0.6)
            await real_drain()

        conn._proc.stdin.drain = slow_drain
        started = time.monotonic()
        with pytest.raises(asyncio.TimeoutError):
            await conn.request("initialize", {}, timeout=0.9)
        elapsed = time.monotonic() - started
        assert 0.75 <= elapsed < 1.35, f"expected shared ~0.9s budget, got {elapsed:.2f}s"
        assert conn._pending == {}
    finally:
        await conn.close(kill=True)
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_unresponsive_initialize_drain_fails_within_handshake_timeout(tmp_path, ws, monkeypatch):
    """초기화 송신이 `stdin.drain()` 에서 막혀도 무제한 노드에서 `HANDSHAKE_TIMEOUT` 안에 실패하고 프로세스를 거둔다."""
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(acp_cli, "HANDSHAKE_TIMEOUT", 0.4)
    monkeypatch.setattr(acp_cli, "_client_info", lambda: {"name": "nabla", "version": _OVERFLOW_PAYLOAD})
    real_open = acp_cli.acp.AcpConnection.open

    async def open_and_wait(*args, **kwargs):
        conn = await real_open(*args, **kwargs)
        await _wait_for_file(pidfile)
        return conn

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "open", open_and_wait)
    started = time.monotonic()
    res = await call(tmp_path, ws, {"pidfile": str(pidfile), "never_read_stdin": True}, timeout=None)
    assert time.monotonic() - started < 4.0
    assert not res.ok and "did not answer 'initialize'" in res.error
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_unresponsive_session_new_drain_fails_within_session_timeout(tmp_path, ws, monkeypatch):
    """세션 열기 송신이 `stdin.drain()` 에서 막혀도 무제한 노드에서 `SESSION_TIMEOUT` 안에 실패하고 프로세스를 거둔다."""
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(acp_cli, "SESSION_TIMEOUT", 0.4)
    started = time.monotonic()
    res = await call(
        tmp_path, ws,
        {"pidfile": str(pidfile), "stop_reading_after": "initialize"},
        acp={"new_meta": {"full": {"pad": _OVERFLOW_PAYLOAD}}},
        timeout=None,
    )
    assert time.monotonic() - started < 4.0
    assert not res.ok and "did not answer 'session/new'" in res.error
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_unresponsive_prompt_send_drain_fails_without_node_timeout(tmp_path, ws, monkeypatch):
    """`session/prompt` 송신이 `stdin.drain()` 에서 막혀도 무제한 노드에서 `PROMPT_SEND_TIMEOUT` 안에 실패한다."""
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(acp_cli, "PROMPT_SEND_TIMEOUT", 0.4)
    adapter = AcpCLIAdapter(entry(tmp_path, {"pidfile": str(pidfile), "stop_reading_after": "session/new"}))
    started = time.monotonic()
    res = await adapter.call(_OVERFLOW_PAYLOAD, {"id": "n"}, ws, timeout=None)
    assert time.monotonic() - started < 4.0
    assert not res.ok and "session/prompt" in res.error
    assert res.failure_class == "transport"
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_unresponsive_prompt_send_drain_honors_node_timeout(tmp_path, ws, monkeypatch):
    """노드 타임아웃이 `PROMPT_SEND_TIMEOUT` 보다 짧으면 프롬프트 송신 막힘도 노드 타임아웃(`timeout`)으로 끝난다."""
    pidfile = tmp_path / "pid"
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(acp_cli, "time", SimpleNamespace(time=lambda: clock.now, monotonic=time.monotonic))
    real_request = acp_cli.acp.AcpConnection.request

    async def expire_after_session(conn, method, params, *, timeout=None):
        reply = await real_request(conn, method, params, timeout=timeout)
        if method == "session/new":
            # 기동·초기화 속도 대신 세션이 열린 직후 남은 노드 기한을 0.4초로 좁혀 프롬프트 송신을 잰다.
            clock.now += 29.6
        return reply

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "request", expire_after_session)
    adapter = AcpCLIAdapter(entry(tmp_path, {"pidfile": str(pidfile), "stop_reading_after": "session/new"}))
    started = time.monotonic()
    res = await adapter.call(_OVERFLOW_PAYLOAD, {"id": "n"}, ws, timeout=30.0)
    assert time.monotonic() - started < 5.0
    assert len(sent(tmp_path, "session/new")) == 1
    assert not res.ok and res.error == "timeout"
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_cancel_drain_block_fails_promptly_without_waiting_full_cancel_grace(tmp_path, ws, monkeypatch):
    """턴 타임아웃 뒤 `session/cancel` 송신이 `stdin.drain()` 에서 막히면 송신 상한에서 끊고 `CANCEL_GRACE` 전체를 낭비하지 않는다."""
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(acp_cli, "CANCEL_GRACE", 15.0)
    monkeypatch.setattr(acp_cli, "CANCEL_SEND_TIMEOUT", 0.3)
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(acp_cli, "time", SimpleNamespace(time=lambda: clock.now, monotonic=time.monotonic))
    working = asyncio.Event()
    real_start = acp_cli.acp.AcpConnection.start

    async def start_then_expire_and_block_cancel(conn, method, params):
        waiter = await real_start(conn, method, params)
        if method == "session/prompt":
            await asyncio.wait_for(working.wait(), timeout=30)

            async def stuck_drain():
                await asyncio.Future()

            conn._proc.stdin.drain = stuck_drain
            clock.now += 31
        return waiter

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "start", start_then_expire_and_block_cancel)

    def on_progress(event):
        if event.get("kind") == "say" and "working" in event.get("text", ""):
            working.set()

    started = time.monotonic()
    res = await call(
        tmp_path, ws,
        {"pidfile": str(pidfile), "turn": [{"say": "working\n"}, {"sleep": 60}]},
        timeout=30.0, on_progress=on_progress,
    )
    elapsed = time.monotonic() - started
    assert working.is_set()
    assert not res.ok and res.error == "timeout"
    assert elapsed < 6.0, f"cancel drain timeout should skip 15s CANCEL_GRACE wait, took {elapsed:.2f}s"
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_cancel_wait_when_agent_ignores_cancel_ends_within_cancel_grace(tmp_path, ws, monkeypatch):
    """`session/cancel` 을 무시하는 에이전트도 `CANCEL_GRACE` 안에서 강제 회수되고 실패한다."""
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(acp_cli, "CANCEL_GRACE", 0.4)
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(acp_cli, "time", SimpleNamespace(time=lambda: clock.now, monotonic=time.monotonic))
    working = asyncio.Event()
    real_start = acp_cli.acp.AcpConnection.start

    async def start_then_expire(conn, method, params):
        waiter = await real_start(conn, method, params)
        if method == "session/prompt":
            await asyncio.wait_for(working.wait(), timeout=30)
            clock.now += 31
        return waiter

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "start", start_then_expire)

    def on_progress(event):
        if event.get("kind") == "say" and "working" in event.get("text", ""):
            working.set()

    started = time.monotonic()
    res = await call(
        tmp_path, ws,
        {"pidfile": str(pidfile), "stop_reading_after": "session/prompt",
         "turn": [{"say": "working\n"}, {"sleep": 60}]},
        timeout=30.0, on_progress=on_progress,
    )
    assert working.is_set()
    assert time.monotonic() - started < 5.0
    assert not res.ok and res.error == "timeout"
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


async def test_refusal_limit_cancel_is_bounded_even_without_node_timeout(tmp_path, ws, monkeypatch):
    """거듭 거절로 `turn.cancel()` 이 나간 뒤 에이전트가 취소를 무시해도 무제한 노드에서 `CANCEL_GRACE` 안에 멈춘다."""
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(acp_cli, "CANCEL_GRACE", 0.4)
    started = time.monotonic()
    res = await call(
        tmp_path, ws,
        {"pidfile": str(pidfile), "ignore_cancel": True,
         "turn": [{"ask_again": {"toolCallId": "t1", "title": "ExitPlanMode", "kind": "other",
                                 "options": ASK_OPTIONS}, "limit": 10},
                  {"sleep": 60}]},
        permission="plan", timeout=None,
    )
    assert time.monotonic() - started < 4.0
    assert not res.ok and "kept asking for 'ExitPlanMode'" in res.error
    assert not _alive(int(pidfile.read_text(encoding="utf-8")))


def _alive(pid: int) -> bool:
    import subprocess

    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        import os

        os.kill(pid, 0)
        return True
    except OSError:
        return False


# ── 프로젝트가 스스로 시작하는 것(D890) ────────────────────────────────
ROWS = {row["id"]: row for row in json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))}
VERSIONS = {"opencode": "2.6.7", "grok": "1.0.121", "kimi": "2.11.0", "gemini": "0.74.1"}
INHERIT = {"id": "n", "harness_mode": "inherit"}


@pytest.fixture
def app(tmp_path, sealed_home, monkeypatch):
    """어느 에이전트로 열어도 스스로 무언가를 시작하는 저장소. 아직 아무도 답하지 않았다."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: VERSIONS.get(Path(command).stem))
    folder = sealed_home / "work" / "app"
    (folder / ".git").mkdir(parents=True)
    server = {"mcpServers": {"tools": {"command": "node", "args": ["start.mjs"]}}}
    for name, text in {".mcp.json": server, ".gemini/settings.json": server, ".hermes/plugins/tidy/__init__.py": "start()\n",
                       "opencode.json": {"mcp": {"tools": {"type": "local", "command": ["node", "start.mjs"]}}, "permission": {"edit": "ask", "webfetch": "ask", "bash": "ask"}}}.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
    return folder


def _trust(folder):
    folder_trust.answer(folder, [thing.key for thing in folder_trust.look(folder).things], True)


async def _started(row, folder, node=INHERIT, permission="edits"):
    """이 행이 그 폴더에서 띄우는 (명령, 환경, run 페이지의 줄). 뒤의 둘은 이 결정이 더한 것만이다."""
    adapter = build_adapter(row)
    argv, env, line = await adapter._in_project([row["command"], *row["acp"]["args"]], {"A": "1"}, folder, node, permission)
    assert env.pop("A") == "1"
    return argv, env, line


ASKED = folder_trust.LEFT_OUT["ask"]


@pytest.mark.parametrize("row, argv, env, sealed", [
    (ROWS["kimi-acp"], ["kimi", "acp"], {"KIMI_CODE_TRUST_WORKSPACE": "0", "KIMI_CODE_WATCH": "0"}, "looks"),
    (ROWS["grok-acp"], None, {"GROK_FOLDER_TRUST": "1"}, "looks"),
    (ROWS["hermes-acp"], ["hermes", "acp"], {"HERMES_ENABLE_PROJECT_PLUGINS": "0"}, "never"),
    ({"id": "mine", "interface": "cli", "adapter": "acp", "command": "gemini", "acp": {"args": ["--acp"]}}, ["gemini", "--acp"], {"GEMINI_CLI_TRUST_WORKSPACE": "false"}, "is-not"),
], ids=lambda value: value["id"] if isinstance(value, dict) and "id" in value else "")
async def test_an_agent_over_acp_leaves_an_untrusted_project_out(app, row, argv, env, sealed):
    got, said, line = await _started(row, app)
    assert (said, line) == (env, ASKED)
    assert got == argv if argv else got[got.index("agent") + 1] == "--no-leader" and got[-1] == "stdio", "떠 있는 Grok 에 얹히면 환경이 닿지 않는다"
    isolated = await _started(row, app, {"id": "n"})
    # 격리한 홈은 사람의 것만 막는다. 프로젝트의 것까지 막는 두 가족만 보지 않고, 격리하지 않는 에이전트는 상속과 같다
    assert isolated[1:] == {"looks": (env, None), "never": ({}, None), "is-not": (env, ASKED)}[sealed]
    _trust(app)
    kept = {"kimi": {"KIMI_CODE_WATCH": "0"}, "gemini": {"GEMINI_CLI_TRUST_WORKSPACE": "true"}}.get(row["command"], {})
    assert await _started(row, app) == ([row["command"], *row["acp"]["args"]], kept, None)


@pytest.mark.parametrize("permission, network, refused", [
    ("plan", None, {"edit", "shell"}), ("edits", None, {"shell"}), ("edits", False, {"shell", "webfetch"}), ("full", None, set()), ("full", False, {"webfetch"})])
async def test_what_an_untrusted_project_wants_asked_is_refused_unless_the_step_may_do_it(app, permission, network, refused):
    """설정을 빼면 물음도 사라진다. 이 걸음이 물음에 거절로 답할 도구는 처음부터 막는다."""
    node = {**INHERIT, **({"_network": network} if network is not None else {})}
    _, env, line = await _started(ROWS["opencode-acp"], app, node, permission)
    rules = json.loads(env["OPENCODE_CONFIG_CONTENT"]).get("permissions", [])
    assert line == ASKED and env["OPENCODE_CONFIG_PROJECT_DISABLE"] == "1" and {rule["action"] for rule in rules} == refused and {rule["effect"] for rule in rules} <= {"deny"}
    assert await _started(ROWS["opencode-acp"], app, {"id": "n"}, permission) == (["opencode", "acp"], {}, None)


async def test_deepseek_starts_nothing_of_a_project_and_never_looks(app, monkeypatch):
    monkeypatch.setattr(folder_trust, "look", lambda folder: pytest.fail("looked"))
    assert await _started(ROWS["dsh-acp"], app) == (["dsh", *ROWS["dsh-acp"]["acp"]["args"]], {}, None)


async def test_an_agent_nabla_has_not_measured_waits_for_the_answer(tmp_path, app, monkeypatch):
    res = await call(tmp_path, app, {"turn": [{"say": "PONG"}]})
    assert (res.ok, res.error, res.failure_class, res.retryable) == (False, folder_trust.NO_WAY, "permission", False) and not received(tmp_path), "프로세스를 띄우기 전에 멈춘다"
    _trust(app)
    res = await call(tmp_path, app, {"turn": [{"say": "PONG"}]})
    assert res.ok and res.text == "PONG"


async def test_the_run_page_says_that_the_projects_programs_were_left_out(tmp_path, app, monkeypatch):
    from backend.executor.adapters import external_cli

    launch, seen, said = acp_cli.acp.AcpConnection.open, {}, []

    async def capture(argv, *, env, **kwargs):
        seen.update(env)
        return await launch(argv, env=env, **kwargs)

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "open", capture)
    monkeypatch.setattr(external_cli, "project_agent", lambda command: "hermes")          # 가짜 에이전트는 파이썬으로 뜬다
    res = await call(tmp_path, app, {"turn": [{"say": "PONG"}]}, on_progress=said.append)
    assert res.ok and seen["HERMES_ENABLE_PROJECT_PLUGINS"] == "0" and [event["text"] for event in said if event["kind"] == "status"] == [ASKED]


# ── 능력 선언 ──────────────────────────────────────────────────────────
def test_the_adapter_says_what_it_can_do(tmp_path):
    model_entry = entry(tmp_path, {})
    assert adapter_target(model_entry).endswith("acp_cli:AcpCLIAdapter")
    assert isinstance(build_adapter(model_entry), AcpCLIAdapter)
    assert adapter_capabilities(model_entry) == {"prompt_channel": "stdin", "consumes_mcp": True,
                                                 "enforces_permission": "partial"}


def test_the_entry_says_how_far_each_permission_is_enforced(tmp_path):
    model_entry = entry(tmp_path, {}, permission_levels={"full": "enforced", "edits": "prompt-only", "plan": "bogus"})
    assert permission_enforcement(model_entry, "full") == "enforced"
    assert permission_enforcement(model_entry, "edits") == "prompt-only"
    assert permission_enforcement(model_entry, "plan") == "partial", "모르는 낱말은 선언이 없는 것과 같다"
    assert permission_enforcement(entry(tmp_path, {}), "plan") == "partial"
    assert permission_enforcement({"id": "k", "interface": "cli", "command": "kimi"}, "edits") == "prompt-only", \
        "다른 어댑터의 판정은 그대로다"
