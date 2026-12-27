"""agy 의 자기 업데이트를 끈다(S19) — agy 를 부르는 백엔드의 자리 다섯이 `AGY_CLI_DISABLE_AUTO_UPDATE=true` 를 싣는다.

이 파일은 자리 넷(사용량 조회 · 인증 프로브와 목록 명령 · 하네스 프로브 · 어댑터)을 잰다. 다섯째인 에이전트 자기 설정의 `agy mcp add` ·
`agy mcp remove`(`native_apps._process_env`, D583)는 그 경로의 가짜 명령 이음매가 있는 `tests/model/test_native_apps.py` 가 잰다.

agy 는 호출마다 자동 업데이터를 돌리고, 마지막 검사가 15분을 넘었으면 자식을 새 콘솔로 띄운다 — `CREATE_NO_WINDOW` 는 그 손자에게
닿지 않는다(scripts/windows/README.md §2, 2026-09-13 실측). 값은 정확히 소문자 `true` 여야 먹는다. 사용자가 셸에 둔 값은 그 사람의
것이라 덮지 않는다. 다른 벤더에는 싣지 않는다 — 가족마다 프로브 env 와 어댑터 env 가 같아야 가용성이 실행과 맞는다.

실 CLI 는 띄우지 않는다 — 자리마다 서브프로세스 이음매를 가짜로 바꿔 넘어간 env 만 본다. PTY · 터미널의 agy TUI 는 범위 밖이다.
"""
from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

from backend import availability, harness_probe, model_refresh, usage
from backend.executor.adapters import antigravity_cli, cli_common, grok_cli
from backend.executor.adapters.antigravity_cli import AntigravityCLIAdapter
from backend.executor.adapters.cli_common import AGY_SELF_UPDATE_ENV, ProcResult, agy_env, clean_env
from backend.executor.adapters.grok_cli import GrokCLIAdapter

# conftest 의 autouse 봉인보다 먼저(수집 시점에) 잡아 둔 원래 이음매 — 몸통이 넘기는 환경을 잰다
_ORIGINAL_LIST = model_refresh._run_list_command
_ORIGINAL_AUTH = availability._run_auth_probe

AGY_ENTRY = {"id": "antigravity", "interface": "cli", "command": "agy", "cli_model": "Gemini 3.6 Flash (High)"}
GROK_ENTRY = {"id": "grok-cli", "interface": "cli", "command": "grok", "cli_model": "grok-4.5", "supports_session": False}


@pytest.fixture(autouse=True)
def _fake_home(monkeypatch, tmp_path):
    """실홈을 tmp 로 — 격리 홈을 만드는 자리(어댑터 · `_family_env`)가 실제 agy · grok 자격증명을 복사하지 않게. 셸의 값도 지운다."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.delenv(AGY_SELF_UPDATE_ENV, raising=False)
    return home


def _fake_run_sync(monkeypatch, seen: list):
    """인증 프로브 · 목록 명령이 공유하는 `cli_common.run_sync` 를 가짜로."""
    def fake(args, *, timeout, env=None, cwd=None):
        seen.append({"args": list(args), "env": env})
        return subprocess.CompletedProcess(list(args), 0, "a\nb\n", "")

    monkeypatch.setattr(cli_common, "run_sync", fake)


def _capture_run_cli(monkeypatch, module, seen: list, stdout: str):
    async def fake(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        seen.append({"args": list(args), "env": dict(env)})
        return ProcResult(0, stdout, "", 0.1, False)

    monkeypatch.setattr(module, "run_cli", fake)


# ── 값 ─────────────────────────────────────────────────────────────────
def test_the_value_is_exactly_lowercase_true():
    """agy 는 `1`·`TRUE`·`yes` 를 무시한다 — 소문자 `true` 만 먹는다."""
    assert AGY_SELF_UPDATE_ENV == "AGY_CLI_DISABLE_AUTO_UPDATE"
    env: dict[str, str] = {"PATH": "x"}
    assert agy_env(env) is env                                  # 받은 사본에 얹어 돌려준다
    assert env == {"PATH": "x", AGY_SELF_UPDATE_ENV: "true"}


def test_a_value_the_user_set_is_kept(monkeypatch):
    """셸의 값은 그 사람의 것이다 — 사용자가 업데이트를 켜 두기로 했으면(`false`) 덮지 않는다. `clean_env` 도 벗기지 않는다."""
    assert agy_env({AGY_SELF_UPDATE_ENV: "false"})[AGY_SELF_UPDATE_ENV] == "false"
    monkeypatch.setenv(AGY_SELF_UPDATE_ENV, "false")
    assert clean_env()[AGY_SELF_UPDATE_ENV] == "false"              # Nabla 가 올린 이름이 아니다 — 벗기지 않는다
    assert agy_env(clean_env())[AGY_SELF_UPDATE_ENV] == "false"


# ── 자리 1: 사용량 조회 ─────────────────────────────────────────────────
def test_the_usage_lookup_turns_self_update_off(monkeypatch, tmp_path):
    """폴링 · Usage 탭 · 실행 중 폴백 검사가 띄우는 `agy -p /usage` — 폴링이 켜져 있으면 매 주기다."""
    seen: dict = {}

    def fake_run(argv, **kw):
        seen.update(argv=list(argv), env=kw.get("env"))
        return subprocess.CompletedProcess(argv, 0, '{"status": "SUCCESS"}', "")

    monkeypatch.setattr(cli_common, "run_sync", fake_run)
    monkeypatch.setattr(usage.shutil, "which", lambda name, *a, **k: str(tmp_path / "agy.exe"))
    usage._fetch_antigravity_quota()
    assert seen["argv"][1:3] == ["-p", "/usage"]
    assert seen["env"][AGY_SELF_UPDATE_ENV] == "true"
    assert "PATH" in {k.upper() for k in seen["env"]}               # clean_env 위에 얹었다(통째로 바꾸지 않았다)


# ── 자리 2: 인증 프로브 · 목록 명령 ─────────────────────────────────────
@pytest.mark.parametrize("seam", ["auth", "list"])
def test_the_probe_seams_turn_self_update_off_for_agy_only(monkeypatch, seam):
    """`agy models` 는 폴링을 꺼도 모델 목록 예열이 약 5분마다 띄운다. 같은 이음매를 지나는 grok 에는 싣지 않는다(어댑터가 안 싣는다)."""
    seen: list = []
    _fake_run_sync(monkeypatch, seen)
    run = _ORIGINAL_AUTH if seam == "auth" else _ORIGINAL_LIST
    run(["agy", "models"])
    run(["grok", "models"])
    agy, grok = seen
    assert agy["args"] == ["agy", "models"] and agy["env"][AGY_SELF_UPDATE_ENV] == "true"
    assert AGY_SELF_UPDATE_ENV not in grok["env"]
    assert agy["env"]["NO_COLOR"] == grok["env"]["NO_COLOR"] == "1"     # 프로브 env 의 나머지는 그대로


@pytest.mark.parametrize("cmd,carries", [
    (["agy", "models"], True), ([r"C:\Tools\AGY.CMD", "models"], True), (["/usr/local/bin/agy"], True),
    (["grok", "models"], False), (["agy-wrapper", "models"], False), ([], False), (None, False),
])
def test_the_probe_environment_knows_agy_by_its_command_name(cmd, carries):
    """경로 · 확장자 · 대소문자와 무관하게 명령 이름으로 안다. 인자 없는 `_probe_env()` 는 예전 그대로다."""
    assert (AGY_SELF_UPDATE_ENV in availability._probe_env(cmd)) is carries
    assert AGY_SELF_UPDATE_ENV not in availability._probe_env()


# ── 자리 3: 하네스 프로브 ───────────────────────────────────────────────
def test_the_harness_probe_family_env_turns_self_update_off_for_agy_only():
    """로스터 프로브(`_Runner`) · 판 조회 · 답 저장소 측정이 쓰는 가족 env — 격리 홈 치환은 그대로다."""
    agy = harness_probe._family_env("agy")
    assert agy[AGY_SELF_UPDATE_ENV] == "true" and Path(agy["HOME"]).is_dir()
    for kind in ("grok", "claude", "codex", "kimi", None):
        assert AGY_SELF_UPDATE_ENV not in harness_probe._family_env(kind), kind


@pytest.mark.parametrize("command,carries", [("agy", True), (r"C:\Tools\agy.exe", True), ("grok", False), ("opencode", False)])
def test_the_help_lookup_env_turns_self_update_off_for_the_agy_family(monkeypatch, command, carries):
    """도움말(`_help_text`)이 쓰는 격리 없는 환경 도우미(`_plain_env`) — clean_env 위에 agy 가족만 스위치를 얹고, 도움말 호출은 그 env 로 돈다."""
    env = harness_probe._plain_env(command)
    assert (env.get(AGY_SELF_UPDATE_ENV) == "true") is carries
    assert "PATH" in {k.upper() for k in env}                       # clean_env 위에 얹었다(통째로 바꾸지 않았다)
    seen: list = []
    _capture_run_cli(monkeypatch, harness_probe, seen, stdout="Usage: x [options]")
    assert asyncio.run(harness_probe._help_text(command))
    assert seen and seen[0]["args"][1:] == ["--help"]
    for call in seen:
        assert (call["env"].get(AGY_SELF_UPDATE_ENV) == "true") is carries, call["args"]


# ── 자리 4: 어댑터(run · 채팅 턴) ───────────────────────────────────────
@pytest.mark.parametrize("node", [{"id": "n"}, {"id": "n", "harness_mode": "inherit"}], ids=["isolated", "inherit"])
def test_the_adapter_turns_self_update_off_in_both_modes(monkeypatch, tmp_path, node):
    """격리가 아니라 `NO_WINDOW` 와 같은 프로세스 위생이라 상속 모드(D111)에도 싣는다."""
    ws = tmp_path / "ws"
    ws.mkdir()
    seen: list = []
    _capture_run_cli(monkeypatch, antigravity_cli, seen, stdout="answer")
    asyncio.run(AntigravityCLIAdapter(AGY_ENTRY).call("p", dict(node), ws))
    assert seen[0]["args"][0] == "agy" and seen[0]["env"][AGY_SELF_UPDATE_ENV] == "true"


def test_the_adapter_keeps_the_users_value(monkeypatch, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    seen: list = []
    monkeypatch.setenv(AGY_SELF_UPDATE_ENV, "false")
    _capture_run_cli(monkeypatch, antigravity_cli, seen, stdout="answer")
    asyncio.run(AntigravityCLIAdapter(AGY_ENTRY).call("p", {"id": "n"}, ws))
    assert seen[-1]["env"][AGY_SELF_UPDATE_ENV] == "false"


# ── 가족마다 프로브 env == 어댑터 env ──────────────────────────────────
@pytest.mark.parametrize("user_value", [None, "false"], ids=["unset", "user-set"])
@pytest.mark.parametrize("name", ["agy", "grok"])
def test_the_probe_carries_the_switch_exactly_when_the_adapter_does(monkeypatch, tmp_path, name, user_value):
    """`test_clean_env_nabla_names` 의 계약(프로브는 실행과 같은 환경에서 묻는다)이 이 이름에도 선다 — agy 는 둘 다 싣고, grok 은
    둘 다 안 싣고, 사용자가 둔 값은 둘 다 그대로 넘긴다."""
    if user_value is not None:
        monkeypatch.setenv(AGY_SELF_UPDATE_ENV, user_value)
    ws = tmp_path / "ws"
    ws.mkdir()
    seen: list = []
    if name == "agy":
        _capture_run_cli(monkeypatch, antigravity_cli, seen, stdout="answer")
        asyncio.run(AntigravityCLIAdapter(AGY_ENTRY).call("p", {"id": "n"}, ws))
    else:
        _capture_run_cli(monkeypatch, grok_cli, seen, stdout='{"text": "x", "usage": {}}')
        asyncio.run(GrokCLIAdapter(GROK_ENTRY).call("p", {"id": "n"}, ws))
    adapter = seen[-1]["env"].get(AGY_SELF_UPDATE_ENV)
    assert availability._probe_env([name, "models"]).get(AGY_SELF_UPDATE_ENV) == adapter
    assert adapter == (user_value or ("true" if name == "agy" else None))
