"""nabla 를 띄운 Claude Code 세션·Orca 창의 표지·자격·강도가 노드에 넘어가지 않는다 (2026-09-29 실측).

그 셸은 자식 전부에게 자기 세션의 이름들을 내보낸다 — `CLAUDECODE`·`CLAUDE_CODE_SESSION_ID`·메시징 소켓과 토큰, `AI_AGENT`,
Orca 창의 훅 자격(`ORCA_AGENT_HOOK_TOKEN` …). 노드는 그 세션·창의 자식이 아니다. `CLAUDE_CODE_EFFORT_LEVEL` 은 `--effort`
보다 세다(claude 2.1.284 · claude-sonnet-5) — 부모의 max 가 노드의 low 를 이겼다(transcript 의 강도 max, 한 낱말 답에 출력
1,817 토큰). 격리 모드는 그 값을 벗기는 것으로 끝나고, 상속 모드는 사용자 settings.json 의 `env` 블록이 같은 변수를 자식 안에서
다시 넣으므로 노드가 강도를 정했으면 어댑터가 그 값을 `--settings` env 로도 싣는다(같은 조건에서 low, 출력 7 토큰). 사용자가
설정한 `CLAUDE_CODE_*` 는 그 사람의 환경이라 둔다.

단언은 env 의 **이름**만 본다 — 값을 비교하면 실패할 때 pytest 가 dict 를 통째로 찍어 셸의 실제 토큰이 로그에 남는다.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.executor.adapters import claude_cli
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult, clean_env
from backend.scratch_trust import TRUST_ENV

# 그 셸이 내보낸 이름(실측) — 부모 세션의 표지와 자격
PARENT_SESSION = ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
                  "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT",
                  "CLAUDE_CODE_EXECPATH", "CLAUDE_PID", "AI_AGENT",
                  "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS",
                  "CLAUDE_CODE_TASK_LIST_ID")
# Orca 가 그 셸에 내보낸 창의 표지와 훅 자격(실측)
PARENT_PANE = ("ORCA_AGENT_HOOK_ENDPOINT", "ORCA_AGENT_HOOK_ENV", "ORCA_AGENT_HOOK_PORT", "ORCA_AGENT_HOOK_TOKEN",
               "ORCA_AGENT_HOOK_TRANSPORT", "ORCA_AGENT_HOOK_VERSION", "ORCA_AGENT_LAUNCH_TOKEN", "ORCA_PANE_KEY",
               "ORCA_TAB_ID", "ORCA_TERMINAL_HANDLE", "ORCA_WORKSPACE_ID", "ORCA_WORKTREE_ID")
EFFORT = ("CLAUDE_EFFORT", "CLAUDE_CODE_EFFORT_LEVEL")
# 폴더 신뢰 표지(D450) — Nabla 가 호출마다 스크래치 노드의 claude 에만 얹는다. 부모(서버 · 이 노드가 띄운 nabla CLI · 사람의 셸)가 물려준
# 값이 다른 폴더의 자식에게 남으면 사용자 폴더 · 프로젝트 설정 거절이 전달되지 않는다.
TRUST_MARKER = (TRUST_ENV,)


@pytest.mark.parametrize("name", PARENT_SESSION + PARENT_PANE + EFFORT + TRUST_MARKER)
def test_the_calling_session_and_pane_do_not_reach_the_child(monkeypatch, name):
    monkeypatch.setenv(name, "from-the-parent")
    names = set(clean_env())
    assert name not in names


def test_the_users_own_settings_stay(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_GIT_BASH_PATH", r"C:\Program Files\Git\bin\bash.exe")
    monkeypatch.setenv("CLAUDE_CODE_MAX_OUTPUT_TOKENS", "64000")
    monkeypatch.setenv("ORCA_APP_VERSION", "1.0.0")              # 창이 아니라 앱 전체의 설정
    names = {k.upper() for k in clean_env()}
    assert {"CLAUDE_CODE_GIT_BASH_PATH", "CLAUDE_CODE_MAX_OUTPUT_TOKENS", "ORCA_APP_VERSION", "PATH"} <= names


def test_gits_runtime_configuration_does_not_carry_the_parents_authorization_header(monkeypatch):
    """R6-A A3 - Git 의 실행 중 설정은 `GIT_CONFIG_PARAMETERS` 와 번호 붙은 `GIT_CONFIG_COUNT` · `GIT_CONFIG_KEY_<n>` · `GIT_CONFIG_VALUE_<n>` 둘로 온다. 부모의
    `http.extraHeader` 가 실은 인증 머리가 자식의 git 에 가지 않게 그 가족을 모두 걷는다(소문자 이름도). 설정 파일을 가리키는 이름은 둔다."""
    family = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "http.extraHeader", "GIT_CONFIG_VALUE_0": "Authorization: Bearer synthetic-git-header",
              "GIT_CONFIG_KEY_1": "core.askPass", "git_config_value_1": "synthetic-askpass",
              "GIT_CONFIG_PARAMETERS": "'http.extraheader'='Authorization: Bearer synthetic-git-header'"}
    for name, value in family.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", r"C:\synthetic\gitconfig")
    env = clean_env()
    names = {k.upper() for k in env}
    assert not names & {name.upper() for name in family}
    assert not any("synthetic-git-header" in value for value in env.values())   # 값을 찍지 않는 단언(위 머리말)
    assert "GIT_CONFIG_GLOBAL" in names


def _call(monkeypatch, tmp_path, node: dict) -> dict:
    home = tmp_path / "home"                         # 격리 설정이 실홈의 자격증명을 복사하지 않게
    home.mkdir(exist_ok=True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setenv("CLAUDE_CODE_EFFORT_LEVEL", "max")
    for name in PARENT_SESSION + PARENT_PANE:
        monkeypatch.setenv(name, "from-the-parent")
    cap: dict = {}

    async def fake(args, *, cwd, env, **_kw):
        cap["args"], cap["env_names"] = list(args), set(env)
        return ProcResult(0, json.dumps({"result": "x", "usage": {}}), "", 0.1, False)

    monkeypatch.setattr(claude_cli, "run_cli", fake)
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    asyncio.run(ClaudeCLIAdapter({"id": "claude-code", "command": "claude"}).call("p", node, ws))
    return cap


def _settings(args: list[str]) -> dict:
    return json.loads(Path(args[args.index("--settings") + 1]).read_text(encoding="utf-8")) if "--settings" in args else {}


@pytest.mark.parametrize("mode", ["isolated", "inherit"])
def test_the_node_effort_goes_as_the_flag_and_the_parent_value_is_stripped(monkeypatch, tmp_path, mode):
    """노드의 low 는 `--effort` 로 가고, 부모의 강도·세션·창 이름은 자식 env 에 없다 — 두 하네스 모드 모두. (argv·env 모양만
    본다 — 실제로 먹는지는 transcript 가 증거다, D130.)"""
    cap = _call(monkeypatch, tmp_path, {"id": "n", "effort": "low", "harness_mode": mode})
    assert cap["args"][cap["args"].index("--effort") + 1] == "low"
    assert not (cap["env_names"] & set(PARENT_SESSION + PARENT_PANE + EFFORT))


def test_only_inherit_nodes_carry_the_effort_in_the_settings_env(monkeypatch, tmp_path):
    """상속 모드에서 사용자 설정 파일의 `CLAUDE_CODE_EFFORT_LEVEL` 을 이기는 것은 settings env 다(실측). 격리 모드에는 싣지
    않는다 — 벗긴 것으로 플래그가 정하고, 싣으면 자식 에이전트의 강도까지 누르며 못 펴는 cmd shim 이 JSON 인자를 거부한다."""
    (tmp_path / "i").mkdir()
    (tmp_path / "h").mkdir()
    isolated = _call(monkeypatch, tmp_path / "i", {"id": "n", "effort": "low", "harness_mode": "isolated"})
    inherit = _call(monkeypatch, tmp_path / "h", {"id": "n", "effort": "low", "harness_mode": "inherit"})
    assert "--settings" not in isolated["args"]
    assert _settings(inherit["args"]).get("env") == {"CLAUDE_CODE_EFFORT_LEVEL": "low"}


@pytest.mark.parametrize("mode", ["isolated", "inherit"])
def test_a_run_never_uses_fast_mode(monkeypatch, tmp_path, mode):
    """빠른 모드는 usage credits 로만 과금되는데 비용 문은 이 호출을 구독으로 센다. 사람이 `~/.claude/settings.json` 에 켜 둔 값은 상속 모드의 호출이 그대로 읽으므로 끄는 이름을 싣는다."""
    cap = _call(monkeypatch, tmp_path, {"id": "n", "harness_mode": mode})
    assert "CLAUDE_CODE_DISABLE_FAST_MODE" in cap["env_names"]


@pytest.mark.parametrize("effort", ["auto", "unset", "12", " low", "none", "ultracode"])
def test_names_the_cli_would_read_differently_stay_out_of_the_env(monkeypatch, tmp_path, effort):
    """env 는 플래그보다 너그럽다 — `auto`·`unset` 은 "보내지 않음", 숫자는 사고 예산이 된다(2.1.284). 강도 이름표에 있는
    것만 싣는다. 플래그 쪽은 종전대로다(CLI 가 모르는 값을 거부한다)."""
    cap = _call(monkeypatch, tmp_path, {"id": "n", "effort": effort, "harness_mode": "inherit"})
    assert "env" not in _settings(cap["args"])


@pytest.mark.parametrize("mode", ["isolated", "inherit"])
def test_a_node_without_an_effort_leaves_the_users_own_setting(monkeypatch, tmp_path, mode):
    """강도를 정하지 않은 노드에는 얹지 않는다 — 그때는 사용자 설정 그대로다(D111)."""
    cap = _call(monkeypatch, tmp_path, {"id": "n", "harness_mode": mode})
    assert "--effort" not in cap["args"]
    assert "env" not in _settings(cap["args"])
