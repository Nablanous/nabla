"""설정 병합·env 자격·서브에이전트 스트림·프로세스 회수를 함께 잠근다."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

from backend.executor.adapters import claude_cli
from backend.executor.adapters.base import is_no_retry_error
from backend.executor.adapters.cli_common import CLIStreamAbort, ProcResult, clean_env, run_cli

KEY = "test-private-approval-key"
ENTRY = {"id": "claude-test", "command": "claude", "dynamic_workflow": {"effort": "ultracode", "requires_effort": "xhigh"}}


@pytest.fixture(autouse=True)
def fake_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli home"))
    monkeypatch.setenv("NABLA_APPROVAL_KEY", "parent-key")
    monkeypatch.setenv("NABLA_API_TOKEN", "parent-token")


def line(obj):
    return json.dumps(obj)


def use(ident="t1", name="Write", parent=None):
    return line({"type": "assistant", "parent_tool_use_id": parent,
                 "message": {"content": [{"type": "tool_use", "id": ident, "name": name, "input": {}}]}})


def result(ident="t1", parent=None):
    return line({"type": "user", "parent_tool_use_id": parent,
                 "message": {"content": [{"type": "tool_result", "tool_use_id": ident}]}})


def hook(name="Write"):
    return line({"type": "system", "subtype": "hook_response", "hook_name": "PreToolUse:" + name,
                 "outcome": "success", "exit_code": 0, "stdout": ""})


@pytest.mark.parametrize("mode", ["isolated", "inherit"])
@pytest.mark.parametrize("permission", ["full", "plan"])
@pytest.mark.parametrize("fanout", ["off", "on"])
async def test_hook_merges_one_settings_file_and_key_only_in_clean_env(monkeypatch, tmp_path, mode, permission, fanout):
    captured = {}
    async def fake(args, **kw):
        captured.update(args=args, **kw)
        for event in [use(), hook(), result()]:
            kw["on_line"](event)
        return ProcResult(0, line({"type": "result", "result": KEY + " ok"}), "", 0)
    monkeypatch.setattr(claude_cli, "run_cli", fake)
    spec = {"id": "n", "effort": "ultracode" if fanout == "on" else "low", "harness_mode": mode, "dynamic_workflow": fanout,
            "_approval_hook": {"key": KEY, "api_base": "http://127.0.0.1:8123", "timeout_sec": 19}}
    answer = await claude_cli.ClaudeCLIAdapter(ENTRY).call("p", spec, tmp_path, artifacts_dir=tmp_path / "artifacts", permission=permission)
    args = captured["args"]
    assert args.count("--settings") == 1
    path = Path(args[args.index("--settings") + 1])
    assert path.is_file()
    settings = json.loads(path.read_text(encoding="utf-8"))
    assert settings["disableAllHooks"] is False
    item = settings["hooks"]["PreToolUse"][0]
    assert item["matcher"] == "*"
    command = item["hooks"][0]
    assert command["onFailure"] == "block" and command["timeout"] == 49
    assert command["command"] == f'"{Path(sys.executable).resolve().as_posix()}" -I -B "{(Path(claude_cli.__file__).resolve().parents[2] / "approval_hook.py").as_posix()}"'
    assert settings.get("useAutoModeDuringPlan") is (False if permission == "plan" else None)
    if mode == "inherit":
        assert path.parent == tmp_path / "artifacts"
        assert settings["env"]["CLAUDE_CODE_EFFORT_LEVEL"] == ("xhigh" if fanout == "on" else "low")
    else:
        assert "--setting-sources" in args and "--strict-mcp-config" in args
        assert "env" not in settings
    if fanout == "on":
        assert settings["ultracode"] is True
    assert args[args.index("--output-format") + 1] == "stream-json"
    assert "--include-hook-events" in args and "--verbose" in args
    assert captured["env"]["NABLA_APPROVAL_KEY"] == KEY
    assert "NABLA_API_TOKEN" not in captured["env"]
    assert KEY not in str(args) + path.read_text(encoding="utf-8") + answer.raw + answer.text + str(answer.native)
    assert answer.ok


def test_parent_approval_key_is_stripped():
    assert "NABLA_APPROVAL_KEY" not in clean_env()


def test_missing_hook_even_on_failed_result_trips():
    check = claude_cli.ApprovalHookTripwire()
    check.feed(use())
    with pytest.raises(CLIStreamAbort, match="approval_hook_missing"):
        check.feed(result())
    assert is_no_retry_error("approval_hook_missing")


def test_subagent_results_and_duplicate_messages_are_counted():
    check = claude_cli.ApprovalHookTripwire()
    for event in [use("parent", "Agent"), hook("Agent"), use("child", parent="parent"), hook(), result("child", "parent"),
                  result("child", "parent"), result("parent")]:
        check.feed(event)
    assert check.results == {"Write": 1, "Agent": 1}
    check.feed(use("child2", parent="parent"))
    with pytest.raises(CLIStreamAbort):
        check.feed(result("child2", "parent"))


async def test_real_fake_stream_process_is_stopped_and_adapter_returns_missing(monkeypatch, tmp_path):
    child = tmp_path / "fake_cli.py"
    child.write_text("import sys,time\n" + f"print({use()!r}, flush=True)\nprint({result()!r}, flush=True)\ntime.sleep(20)\n", encoding="utf-8", newline="\n")
    async def fake(args, **kw):
        return await run_cli([sys.executable, "-I", "-B", str(child)], **kw)
    monkeypatch.setattr(claude_cli, "run_cli", fake)
    spec = {"id": "n", "_approval_hook": {"key": KEY, "api_base": "http://127.0.0.1:8123", "timeout_sec": 1}}
    answer = await asyncio.wait_for(claude_cli.ClaudeCLIAdapter(ENTRY).call("p", spec, tmp_path), 8)
    assert not answer.ok and answer.error == "Permission denied."
    assert answer.raw_error == "approval_hook_missing" and answer.failure_class == "permission" and not answer.retryable
    assert answer.duration < 8


async def test_key_is_redacted_before_progress_truncation(monkeypatch, tmp_path):
    events = []
    async def fake(args, **kw):
        command = line({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "p", "name": "Bash",
                        "input": {"command": "x" * 115 + KEY}}]}})
        text = line({"type": "assistant", "message": {"content": [{"type": "text", "text": "x" * 195 + KEY}]}})
        for event in [command, hook("Bash"), result("p"), text]:
            kw["on_line"](event)
        return ProcResult(0, line({"type": "result", "result": "ok"}), "", 0)
    monkeypatch.setattr(claude_cli, "run_cli", fake)
    spec = {"id": "n", "_approval_hook": {"key": KEY, "api_base": "http://127.0.0.1:8123", "timeout_sec": 1}}
    answer = await claude_cli.ClaudeCLIAdapter(ENTRY).call("p", spec, tmp_path, on_progress=events.append)
    assert answer.ok and [e["kind"] for e in events] == ["tool", "result", "say"]
    assert KEY[:5] not in json.dumps(events)


async def test_timeout_raw_stderr_is_redacted(monkeypatch, tmp_path):
    async def fake(args, **kw):
        return ProcResult(-1, KEY, KEY, 1, timed_out=True)
    monkeypatch.setattr(claude_cli, "run_cli", fake)
    spec = {"id": "n", "_approval_hook": {"key": KEY, "api_base": "http://127.0.0.1:8123", "timeout_sec": 1}}
    answer = await claude_cli.ClaudeCLIAdapter(ENTRY).call("p", spec, tmp_path)
    assert answer.error == "timeout" and KEY not in answer.raw
