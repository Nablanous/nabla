"""Grok Build 2.x 와 옛 Grok 1.x 를 같은 어댑터로 도는 데 잠그는 것(D862).

값은 2026-12-25 에 실제 실행 파일 셋(1.0.13 · 1.0.116 · 2.0.25)을 빈 집에서 가짜 모델로 띄워 잰 것이다. 여기서는 실행 파일을 띄우지 않고, 그 실측이 고른
argv · 환경이 그대로 나가는지만 본다. 격리 홈과 설정은 `test_grok_isolation.py`, 돈은 `tests/model/test_grok_spend_fence.py`, 상속 모드는 `test_harness_inherit_flags.py` 가 잠근다.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from backend import availability, model_catalog, model_discovery, spend_gate, usage, usage_sources
from backend.agent_login import PromptWatcher, sign_in_page
from backend.executor.adapters import acp_cli, isolation
from _grok_cli import ACP, MODES, NEW, OLD, OLDEST, home, run, values, ws  # noqa: F401 - `home` 과 `ws` 는 픽스처다
from _models import load_models

OUT_2X = "You are logged in with SpaceXSI.\n\nDefault model: grok-4.7\n\nAvailable models:\n  * grok-4.7 (default)\n  - grok-4.7-build-fast\n  - composer-2.5\n" \
         "  - claude-opus-5-6\n  - gpt-6-2-sol\n  - gemini-4-argon\n"


# ── 권한 ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("mode", MODES)
def test_edits_opens_only_edits_inside_the_workspace(home, ws, monkeypatch, mode):
    """헤드리스 `acceptEdits` 는 세 판 모두 첫 편집에서 턴을 끝냈다("permission required"). `Edit(./**)` 는 작업 폴더 안만 열고, `Edit` · `Edit(**)` 는 밖에도 썼다.
    셸과 MCP 는 막아야 턴이 끝까지 간다 - 막지 않으면 첫 명령에서 취소된다."""
    args = run(monkeypatch, ws, {"harness_mode": mode}, permission="edits")["args"]
    assert args[args.index("--permission-mode") + 1] == "acceptEdits"
    assert values(args, "--allow") == ["Edit(./**)", "Task"]
    assert values(args, "--deny") == ["Bash", "MCPTool"]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("version", [OLD, OLDEST, None, "x"])
def test_edits_opens_nothing_on_a_version_that_writes_outside(home, ws, monkeypatch, mode, version):
    """1.x 에서는 같은 규칙이 밖을 열었다 - 다른 폴더에서 시작한 자식(`cwd`), 폴더 안의 링크, 1.0.13 은 빈칸이나 따옴표를 앞세운 경로까지(2026-12-25 실측). 판을 모르면 옛 판이다."""
    args = run(monkeypatch, ws, {"harness_mode": mode}, permission="edits", version=version)["args"]
    assert values(args, "--allow") == [] and values(args, "--deny") == ["Bash", "MCPTool"]


def test_edits_without_fan_out_does_not_open_child_agents(home, ws, monkeypatch):
    args = run(monkeypatch, ws, {"dynamic_workflow": "off"}, permission="edits")["args"]
    assert values(args, "--allow") == ["Edit(./**)"] and "--no-subagents" in args


@pytest.mark.parametrize("version", [NEW, OLD, None])
def test_children_off_also_takes_the_scheduler_away(home, ws, monkeypatch, version):
    """1.x 의 예약 도구는 자식을 꺼도 새 에이전트를 띄워 파일을 썼다. 셋을 함께 빼야 한다 - 하나만 빼면 1.0.13 이 시작하지 못한다. 2.x 에는 그 도구가 없다."""
    cap = run(monkeypatch, ws, {"dynamic_workflow": "off"}, permission="full", version=version)
    assert values(cap["args"], "--disallowed-tools") == ([] if version == NEW else ["scheduler_create,scheduler_list,scheduler_delete"])
    assert "--no-subagents" in cap["args"] and (cap["env"]["GROK_SUBAGENTS"], cap["env"]["GROK_WORKFLOWS"]) == ("0", "0")


@pytest.mark.parametrize("mode", MODES)
def test_plan_denies_what_a_personal_allow_rule_could_open(home, ws, monkeypatch, mode):
    """Grok 의 규칙은 deny 가 allow 를 이긴다. 도구 목록이 첫 줄이고, 이 줄은 사람의 허락 규칙(상속 모드에서는 그대로 산다)이 그 목록을 비껴도 남는 둘째 줄이다."""
    cap = run(monkeypatch, ws, {"harness_mode": mode}, permission="plan")
    assert values(cap["args"], "--deny") == ["Bash", "Edit", "MCPTool"] and values(cap["args"], "--allow") == []
    assert (cap["env"]["GROK_SUBAGENTS"], cap["env"]["GROK_WORKFLOWS"]) == ("0", "0")


def test_full_sends_novalues(home, ws, monkeypatch):
    args = run(monkeypatch, ws, permission="full")["args"]
    assert "--deny" not in args and "--allow" not in args


LINE = "permission required: Write `C:/elsewhere/a.txt` was not run, as a headless run cannot ask for approval"
CANCELLED = json.dumps({"text": "I will write it.", "stopReason": "cancelled", "usage": {}})


def test_a_refused_edit_says_what_was_refused(home, ws, monkeypatch):
    """2.x 는 거절을 표준 오류에만 적고 답에는 `cancelled` 만 남긴다 - 그 줄이 없으면 사람은 왜 멈췄는지 모른다."""
    res = run(monkeypatch, ws, permission="edits", stderr=f"noise\n{LINE}\n", stdout=CANCELLED)["result"]
    assert not res.ok and "C:/elsewhere/a.txt" in res.error and "needs Grok Build 2.x" not in res.error


@pytest.mark.parametrize("version,stdout,stderr,said", [
    (OLDEST, CANCELLED, "", "this is Grok 1.0.13."),
    (OLD, json.dumps({"type": "result", "is_error": True, "subtype": "error", "result": ""}), LINE, "this is Grok 1.0.116."),
    (None, CANCELLED, "", "a version Nabla could not read."),
])
def test_an_edit_an_old_version_cannot_make_says_what_to_do(home, ws, monkeypatch, version, stdout, stderr, said):
    res = run(monkeypatch, ws, permission="edits", version=version, stdout=stdout, stderr=stderr)["result"]
    assert not res.ok and "needs Grok Build 2.x" in res.error and said in res.error and "Update Grok Build, or give this agent full access." in res.error
    assert res.retryable is False                       # 다시 불러도 같은 자리에서 멈춘다
    # 거절이 아닌 실패에는 이 말을 붙이지 않는다
    other = run(monkeypatch, ws, permission="edits", version=version, stdout='{"type":"error","message":"no such model"}')["result"]
    assert other.error == "no such model" and other.retryable


def test_the_child_cap_is_sent_under_both_names(home, ws, monkeypatch):
    """2.0.25 는 1.0.13 의 이름을 듣지 않았다(상한 1 에 자식 넷이 함께 돌았다)."""
    env = run(monkeypatch, ws, {"dynamic_workflow": "on", "fanout_limits": {"max_concurrent": 3}})["env"]
    assert env["GROK_SUBAGENT_SAMPLING_LIMIT"] == env["GROK_MAX_CONCURRENT_SUBAGENTS"] == "3"


# ── 프로세스 위생 ──────────────────────────────────────────────────────
@pytest.mark.parametrize("mode", MODES)
def test_remote_control_and_the_updater_are_off_in_every_node(home, ws, monkeypatch, mode):
    """`grok agent stdio` 는 켜 둔 Remote Control 이 세는 자리다 - 짝지은 휴대폰이 노드의 도구 승인에 답할 수 있다. 상속 모드에서도 노드의 승인은 Nabla 의 몫이다."""
    monkeypatch.setenv("GROK_REMOTE_CONTROL", "1")
    node = {"harness_mode": mode}
    for env in (run(monkeypatch, ws, node)["env"], acp_cli.acp_env(ACP, isolated=mode == "isolated")):
        assert env["GROK_REMOTE_CONTROL"] == "0" and env["GROK_DISABLE_AUTOUPDATER"] == "1"
    probe = availability._probe_env(["grok", "models"])
    assert probe["GROK_REMOTE_CONTROL"] == "0" and probe["GROK_DISABLE_AUTOUPDATER"] == "1"
    assert "GROK_DISABLE_AUTOUPDATER" not in availability._probe_env(["agy", "models"])        # 다른 벤더의 프로브에는 싣지 않는다


def test_a_runtime_nobody_used_for_two_weeks_is_removed(home, monkeypatch):
    """2.x 는 옛 판의 폴더(하나에 401MB)를 스스로 치우지 않는다. 쓴 때는 `.lock-<이름>` 의 시각이고, 마지막에 쓴 판은 오래됐어도 남긴다."""
    folder = isolation.cli_home_root() / "grok-runtime"
    now = isolation.time.time()

    def unpacked(letter: str, days: float) -> Path:
        runtime = folder / (letter * 64)
        runtime.mkdir(parents=True)
        (runtime / ".unpacked").write_text("x", encoding="utf-8")
        lock = folder / f".lock-{runtime.name}"
        lock.write_text("", encoding="utf-8")
        (folder / f".host-{runtime.name}@windows@1").write_text("", encoding="utf-8")
        os.utime(lock, (now - days * 86400,) * 2)
        return runtime

    old, recent, newest = unpacked("a", 40), unpacked("b", 3), unpacked("c", 1)
    (folder / "notes").mkdir()                                  # 모르는 이름은 건드리지 않는다
    assert isolation.isolated_grok_runtime() == folder
    assert not old.exists() and recent.is_dir() and newest.is_dir() and (folder / "notes").is_dir()
    assert not [p.name for p in folder.iterdir() if "a" * 64 in p.name]

    for runtime in (recent, newest):
        os.utime(folder / f".lock-{runtime.name}", (now - 90 * 86400 - (runtime == recent),) * 2)
    isolation.isolated_grok_runtime()
    assert not recent.exists() and newest.is_dir()


def test_a_runtime_in_use_does_not_stop_a_node(home, monkeypatch):
    """Windows 는 도는 판의 폴더를 옮기지 못하게 한다 - 그때는 그대로 두고 노드는 돈다."""
    folder = isolation.cli_home_root() / "grok-runtime"
    for letter, when in (("a", 1), ("b", 2)):
        (folder / (letter * 64)).mkdir(parents=True)
        os.utime(folder / (letter * 64), (when, when))

    def busy(self, target):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(Path, "rename", busy)
    assert isolation.isolated_grok_runtime() == folder
    assert (folder / ("a" * 64)).is_dir() and (folder / ("b" * 64)).is_dir()


def test_isolated_homes_share_one_runtime_folder_that_is_not_the_person_s(home, ws, monkeypatch):
    """2.x 는 새 GROK_HOME 마다 401 MB 를 푼다. 노드마다 홈이 갈려도 그 폴더는 하나이고, 사람의 `~/.grok` 이 아니다."""
    first = run(monkeypatch, ws, {"id": "a"}, context_md="ctx")["env"]
    second = run(monkeypatch, ws, {"id": "b"}, context_md="ctx")["env"]
    assert first["GROK_HOME"] != second["GROK_HOME"]
    assert first["GROK_AGENT_HOST_RUNTIME_DIR"] == second["GROK_AGENT_HOST_RUNTIME_DIR"]
    shared = Path(first["GROK_AGENT_HOST_RUNTIME_DIR"])
    assert shared.is_dir() and shared.is_relative_to(isolation.cli_home_root()) and home not in shared.parents
    assert "GROK_AGENT_HOST_RUNTIME_DIR" not in run(monkeypatch, ws, {"harness_mode": "inherit"})["env"]


# ── 어느 판을 부르는가 ──────────────────────────────────────────────────
NPM_SHIM = """@ECHO off\r
GOTO start\r
:find_dp0\r
SET dp0=%~dp0\r
EXIT /b\r
:start\r
SETLOCAL\r
CALL :find_dp0\r
\r
IF EXIST "%dp0%\\node.exe" (\r
  SET "_prog=%dp0%\\node.exe"\r
) ELSE (\r
  SET "_prog=node"\r
  SET PATHEXT=%PATHEXT:;.JS;=;%\r
)\r
\r
endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\node_modules\\@xai-official\\grok\\bin\\grok" %*\r
"""


def _npm(tmp_path, monkeypatch, package="@xai-official/grok"):
    prefix = tmp_path / "npm"
    script = prefix / "node_modules" / package / "bin" / "grok"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env node\n", encoding="utf-8")
    if sys.platform == "win32":
        (prefix / "grok.cmd").write_text(NPM_SHIM.replace("@xai-official\\grok", package.replace("/", "\\")), encoding="utf-8", newline="")
        (prefix / "node.exe").write_bytes(b"MZ")
    else:
        script.chmod(0o755)
        (prefix / "grok").symlink_to(script)
    monkeypatch.setenv("PATH", str(prefix))


def _native(home) -> Path:
    exe = home / ".grok" / "bin" / ("grok.exe" if sys.platform == "win32" else "grok")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"MZ" if sys.platform == "win32" else b"\x7fELF")
    exe.chmod(0o755)
    return exe


def test_an_npm_install_runs_the_version_the_person_updated_to(home, ws, tmp_path, monkeypatch):
    """npm 의 실행기는 `GROK_HOME/bin` 을 먼저 본다. 격리 홈으로 그대로 띄우면 사람이 2.x 로 올린 뒤에도 노드는 처음 풀린 1.0.116 으로 돌았다(2026-12-25 실측)."""
    _npm(tmp_path, monkeypatch)
    assert isolation.grok_binary("grok") == "grok"                       # 사람의 홈에 실행 파일이 없으면 실행기에 맡긴다
    exe = _native(home)
    assert Path(isolation.grok_binary("grok")) == exe
    assert Path(run(monkeypatch, ws)["args"][0]) == exe
    assert run(monkeypatch, ws, {"harness_mode": "inherit"})["args"][0] == "grok"   # 상속 모드는 실행기가 이미 그 파일을 부른다


def test_another_command_named_grok_is_left_alone(home, tmp_path, monkeypatch):
    _npm(tmp_path, monkeypatch, package="@someone/wrapper")
    _native(home)
    assert isolation.grok_binary("grok") == "grok"
    assert isolation.grok_binary("no-such-grok") == "no-such-grok"


# ── ACP ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("permission,node,rules", [
    ("full", {}, []), ("full", {"dynamic_workflow": "off"}, ["scheduler_create"]),
    ("edits", {}, ["Bash", "MCPTool", "scheduler_create"]), ("plan", {}, ["Bash", "MCPTool", "Edit", "scheduler_create"])])
@pytest.mark.parametrize("mode", MODES)
def test_acp_puts_the_denials_before_the_agent_command(home, ws, monkeypatch, permission, node, rules, mode):
    """세 판 모두 `mkdir` 을 묻지 않고 돌렸다 - 묻는 말에 거절로 답하는 것만으로는 plan 이 상한이 아니다. 최상위의 `--deny` 는 `agent stdio` 에도 걸린다(1.0.116 · 2.0.25).
    규칙은 코드에 있다 - 행의 칸에 있을 때는 손으로 고친 행에서 그 칸이 빠지면 제한 없이 떴다."""
    seen: dict = {}

    async def open_(argv, *, cwd, env, **_kw):
        seen.update(argv=list(argv), env=dict(env))
        raise acp_cli.acp.AcpStartError("stop here")

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "open", open_)
    row = {**ACP, "acp": {**ACP["acp"], "permission_args": {"plan": [], "edits": []}}}
    asyncio.run(acp_cli.AcpCLIAdapter(row).call("p", {"id": "n", "harness_mode": mode, **node}, ws, permission=permission))
    before = seen["argv"][1:seen["argv"].index("agent")]
    assert before == [arg for rule in rules for arg in ("--deny", rule)] and seen["argv"][-1] == "stdio"
    # 자식의 일은 `decide` 가 거절하고 그 거절이 턴을 끝낸다 - 제한한 노드에는 자식 도구를 주지 않는다
    assert (seen["env"].get("GROK_SUBAGENTS"), seen["env"].get("GROK_WORKFLOWS")) == (("0", "0") if rules else (None, None))


def test_a_permission_nobody_knows_gets_the_narrowest_limits():
    assert acp_cli._grok_limits("something", alone=True) == acp_cli._grok_limits("plan", alone=True)


# ── 모델 목록 · 비용 ───────────────────────────────────────────────────
def test_the_2x_model_list_comes_from_the_sign_in_probe(monkeypatch):
    """2.x 는 `models_cache.json` 을 쓰지 않는다 - 로그인 프로브가 이미 받은 글이 유일한 목록이다. 다른 회사의 모델은 첫 요청부터 선불 크레딧이라 저절로 들이지 않는다."""
    entry = {"id": "grok-cli", "interface": "cli", "command": "grok", "submodels": ["grok-4.7"], "auth_probe": {
        "command": ["grok", "models"], "unauthenticated_marker": "not authenticated"}}
    monkeypatch.setattr(availability, "_run_auth_probe", lambda cmd, **_kw: type("R", (), {"returncode": 0, "stdout": OUT_2X, "stderr": ""})())
    availability.clear_cache()
    assert availability.auth_probe_state(entry) is True
    assert model_discovery.discover_grok()["submodels"] == ["grok-4.7", "grok-4.7-build-fast", "composer-2.5"]
    assert model_discovery.apply_discovery([entry])[0]["submodels"] == ["grok-4.7", "grok-4.7-build-fast", "composer-2.5"]


def test_the_signed_out_list_says_nothing_about_models(monkeypatch):
    out = "You are not authenticated.\n\nDefault model: default\n\nAvailable models:\n  * default (default)\n"
    monkeypatch.setattr(availability, "_run_auth_probe", lambda cmd, **_kw: type("R", (), {"returncode": 0, "stdout": out, "stderr": ""})())
    availability.clear_cache()
    entry = {"id": "grok-cli", "interface": "cli", "command": "grok",
             "auth_probe": {"command": ["grok", "models"], "unauthenticated_marker": "not authenticated"}}
    assert availability.auth_probe_state(entry) is False and model_discovery.discover_grok() is None


@pytest.mark.parametrize("model,basis", [
    ("claude-opus-5-6", "billing_note"), ("gpt-6-2-sol", "billing_note"), ("auto-smart", "billing_note"),
    ("grok-4.7", "declared"), ("composer-2.5", "declared"), (None, "declared"), ("auto", "declared")])
def test_a_subscription_declaration_does_not_cover_other_vendors_models(model, basis):
    """플랜은 자기 회사의 모델만 낸다. 사람이 이 에이전트를 구독이라고 적었어도 `grok -m claude-…` 는 선불 크레딧에서 나간다."""
    row = next(m for m in load_models() if m["id"] == "grok-cli")
    got = spend_gate.billing_class({"model": model}, row, account={"billing": "subscription"})
    assert got == {"class": "metered" if basis == "billing_note" else "subscription", "basis": basis}


def test_the_rule_is_only_about_the_grok_command():
    assert model_catalog.outside_plan({"interface": "cli", "command": "claude"}, "claude-opus-5-6") is None
    assert model_catalog.outside_plan({"interface": "api", "command": "grok"}, "claude-opus-5-6") is None
    assert model_catalog.outside_plan(None, "x") is None


# ── 로그인 · 사용량 ────────────────────────────────────────────────────
def test_the_2x_sign_in_page_reaches_the_card():
    """2.0.25 의 `grok login` 은 장치 코드 없이 이 주소 하나를 찍는다."""
    page = "https://cursor.com/loginDeepControl?challenge=c&uuid=u&mode=login&redirectTarget=cli&surface=grok-build"
    assert sign_in_page("grok", page) == page
    assert sign_in_page("grok", page.replace("cursor.com", "cursor.com.example")) is None
    assert PromptWatcher("grok").feed(f"Open this link to sign in:\r\n\r\n{page}\r\n") == {"url": page, "code": None, "paste": False}


def test_a_2x_sign_in_is_never_sent_to_the_old_billing_address(tmp_path, monkeypatch):
    path = tmp_path / "auth.json"
    monkeypatch.setattr(usage_sources, "credential_paths", lambda vendor: [path])
    monkeypatch.setattr(usage_sources, "_request", lambda *_a: pytest.fail("a token left for the wrong company"))
    for scope in ("cursor::session", "https://auth.x.ai.example::1", "http://auth.x.ai::1", "xai"):
        path.write_text(json.dumps({scope: {"key": "sentinel"}}), encoding="utf-8")
        got = usage_sources.grok_billing()
        assert got["status"] == "no_data" and "grok.com/dashboard/usage" in got["error"] and "sentinel" not in json.dumps(got)


def test_2x_sessions_count_toward_today(home, monkeypatch, tmp_path):
    """2.x 는 `unified.jsonl` 에 추론 줄을 적지 않고 세션마다 `usage.json` 을 남긴다. 한 턴이 빈 머리줄과 실제 줄 둘로 적힌다."""
    now = usage._now_iso()
    turn = {"endedAt": now, "inputTokens": 1030, "outputTokens": 7, "cachedReadTokens": 100, "modelCalls": 2}
    doc = {"sessionId": "s", "turns": [{**turn, "inputTokens": 0, "outputTokens": 0, "modelCalls": 0}, turn,
                                       {**turn, "endedAt": "2000-01-01T00:00:00Z"}, {"endedAt": now, "modelCalls": 1}, "junk"]}
    for root in (home / ".grok", isolation.cli_home_root() / "grok-home-n1"):
        path = root / "agent-host" / "sessions" / "s" / "usage.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(doc), encoding="utf-8")
    broken = home / ".grok" / "agent-host" / "sessions" / "t" / "usage.json"
    broken.parent.mkdir(parents=True)
    broken.write_text("{", encoding="utf-8")
    monkeypatch.setattr(usage, "_grok_log_paths", lambda: [])
    got = usage.grok_usage()
    assert got["status"] == "ok" and got["requests_today"] == 6 and got["unknown_token_calls_today"] == 2
    assert got["tokens_today"] == {"input": 2060, "output": 14, "total": 2074}
