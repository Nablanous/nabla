"""Hermes · OpenCode 격리 홈과 Kimi 계정 폴더(D721).

격리 모드(불변식 7)의 Hermes · OpenCode 는 사람의 프로필 · XDG 설정을 읽지 않고, 자격만 실제 파일을 잇고 설정은 모델 · 제공자 키만 옮긴
격리 폴더로 돈다. 상속 모드는 그 반대 - 격리 변수가 하나도 없고 사람의 폴더에 아무것도 쓰지 않는다. Kimi 는 계정을 고른 노드가 그 계정
폴더로 돈다(상속은 `KIMI_CODE_HOME`, 격리는 계정별 격리 홈).

실 서브프로세스는 띄우지 않는다 - 어댑터 네임스페이스의 `run_cli` 를 갈아끼워 argv · env 만 뜬다. 실제 CLI 측정은 결정 조각 D721 에 있다.
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
import yaml

from backend.executor import acp
from backend.executor.adapters import external_cli, isolation
from backend.executor.adapters.acp_cli import AcpCLIAdapter, acp_env
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.external_cli import ExternalCLIAdapter
# conftest 의 밀폐(`_hermetic_kimi_isolated_creds`)가 갈아끼우기 전의 진짜 함수 - 수집 때 잡아 둔다
from backend.usage import _kimi_extra_creds_paths as _real_kimi_extra_creds_paths

HERMES_ENTRY = {"id": "hermes", "interface": "cli", "adapter": "external", "command": "hermes",
                "cli_model": "claude-sonnet-5",
                "cli": {"args": ["--profile", "personal", "-z", "{prompt}"], "model_args": ["-m", "{model}"],
                        "output": "text", "family": "hermes"}}
OPENCODE_ENTRY = {"id": "opencode", "interface": "cli", "adapter": "external", "command": "opencode",
                  "cli": {"args": ["run", "{prompt}"], "output": "text", "family": "opencode"}}
HERMES_ACP = {"id": "hermes-acp", "interface": "cli", "adapter": "acp", "command": "hermes",
              "acp": {"args": ["acp"], "family": "hermes"}}
OPENCODE_ACP = {"id": "opencode-acp", "interface": "cli", "adapter": "acp", "command": "opencode",
                "acp": {"args": ["acp"], "family": "opencode"}}
INHERIT = {"id": "n", "harness_mode": "inherit"}
ISOLATED = {"id": "n"}
HERMES_SWITCHES = set(isolation.HERMES_ISOLATION_ENV)
OPENCODE_SWITCHES = set(isolation.OPENCODE_ISOLATION_ENV)
XDG = {"XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"}

PERSONAL_HERMES = {
    "_config_version": 37,
    "model": {"default": "claude-sonnet-5-5", "provider": "anthropic"},
    "providers": {"anthropic": {"base_url": "https://example.invalid"}},
    "agent": {"reasoning_effort": "high", "personality": "personal-voice"},
    "mcp_servers": {"personal": {"command": "personal-mcp"}},
    "plugins": {"enabled": ["personal-plugin"]},
    "hooks": {"pre_tool": "personal-hook"},
}
PERSONAL_OPENCODE = {"$schema": "https://opencode.ai/config.json", "model": "anthropic/claude-sonnet-5",
                     "provider": {"anthropic": {}}, "mcp": {"personal": {"type": "local", "command": ["x"]}},
                     "plugin": ["personal-plugin"], "permission": {"bash": "allow"}, "instructions": ["~/rules.md"]}


@pytest.fixture
def real(tmp_path, monkeypatch):
    """사람의 홈을 tmp 로 옮기고 Hermes 프로필 · OpenCode XDG 폴더를 심는다. 격리 홈도 tmp 안이다."""
    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    for name in ("HERMES_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "KIMI_CODE_HOME", "OPENCODE_DB",
                 *isolation.OPENCODE_CONFIG_ENV, *HERMES_SWITCHES, *OPENCODE_SWITCHES):
        monkeypatch.delenv(name, raising=False)
    root = (home / "AppData" / "Local" / "hermes") if sys.platform == "win32" else home / ".hermes"
    profile = root / "profiles" / "personal"
    (profile / "memories").mkdir(parents=True)
    (profile / "config.yaml").write_text(yaml.safe_dump(PERSONAL_HERMES), encoding="utf-8")
    (profile / "auth.json").write_text('{"fixture": "hermes-auth"}', encoding="utf-8")
    (profile / ".env").write_text("FIXTURE=1\n", encoding="utf-8")
    (profile / "SOUL.md").write_text("personal soul", encoding="utf-8")
    (profile / "memories" / "MEMORY.md").write_text("personal memory", encoding="utf-8")
    config = home / ".config" / "opencode"
    config.mkdir(parents=True)
    (config / "opencode.json").write_text(json.dumps(PERSONAL_OPENCODE), encoding="utf-8")
    (config / "AGENTS.md").write_text("personal rules", encoding="utf-8")
    data = home / ".local" / "share" / "opencode"
    data.mkdir(parents=True)
    (data / "auth.json").write_text('{"fixture": "opencode-auth"}', encoding="utf-8")
    return {"home": home, "profile": profile, "opencode_config": config, "opencode_data": data,
            "cli_home": tmp_path / "cli-home"}


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "ws"
    d.mkdir()
    return d


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _shares(dst: Path, src: Path) -> bool:
    """자격 파일을 잇는다 - 링크가 되는 파일시스템은 링크, 아니면 같은 내용의 사본(`_share_file` 의 떨어지는 길)."""
    if dst.is_symlink():
        return dst.resolve() == src.resolve()
    return dst.is_file() and dst.read_bytes() == src.read_bytes()


def _call(monkeypatch, entry, node, ws):
    cap: dict = {}

    async def run(args, *, cwd, env, input_text=None, timeout=None, **_kw):
        cap["args"], cap["env"] = list(args), dict(env)
        return ProcResult(0, "answer", "", 0.1, False)

    monkeypatch.setattr(external_cli, "run_cli", run)
    asyncio.run(ExternalCLIAdapter(entry).call("p", node, ws))
    return cap


# ── Hermes ─────────────────────────────────────────────────────────────
def test_an_isolated_hermes_run_gets_a_profile_with_only_model_keys_and_shared_credentials(monkeypatch, ws, real):
    before = _snapshot(real["home"])
    called = _call(monkeypatch, HERMES_ENTRY, dict(ISOLATED), ws)
    assert called["args"][called["args"].index("-z") + 1] == "p", "사람의 프로필에 있던 SOUL 이 프롬프트에 실렸다"
    env = called["env"]
    home = Path(env["HERMES_HOME"])
    # `--profile personal` 과 같은 폴더에 닿게 프로필 꼴(…/profiles/personal)이고 격리 홈 아래다
    assert home.parent.name == "profiles" and home.name == "personal"
    assert home.is_relative_to(real["cli_home"])
    assert {k: env[k] for k in HERMES_SWITCHES} == isolation.HERMES_ISOLATION_ENV
    config = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    assert config == {"_config_version": 37, "model": PERSONAL_HERMES["model"],
                      "providers": PERSONAL_HERMES["providers"], "agent": {"reasoning_effort": "high"}}
    assert _shares(home / "auth.json", real["profile"] / "auth.json")
    assert _shares(home / ".env", real["profile"] / ".env")
    assert not (home / "SOUL.md").exists() and not (home / "memories").exists()
    assert _snapshot(real["home"]) == before, "격리 실행이 사람의 Hermes 프로필에 썼다"


def test_an_inherit_hermes_run_has_no_isolation_and_writes_nothing(monkeypatch, ws, real):
    before = _snapshot(real["home"])
    env = _call(monkeypatch, HERMES_ENTRY, dict(INHERIT), ws)["env"]
    assert "HERMES_HOME" not in env and not HERMES_SWITCHES & set(env)
    assert not real["cli_home"].exists() or not any(real["cli_home"].glob("hermes-home*"))
    assert _snapshot(real["home"]) == before


def test_hermes_isolation_never_writes_a_stale_env_copy_back(real):
    env = isolation.isolation_env("hermes", env={**os.environ}, argv=["--profile", "personal"], instance="n")
    home = Path(env["HERMES_HOME"])
    (home / ".env").unlink()
    (home / ".env").write_text("CHANGED=1\n", encoding="utf-8")      # 격리 쪽의 더 새 사본
    os.utime(home / ".env", (2_000_000_000, 2_000_000_000))
    isolation.isolation_env("hermes", env={**os.environ}, argv=["--profile", "personal"], instance="n")
    assert (real["profile"] / ".env").read_text(encoding="utf-8") == "FIXTURE=1\n"
    assert _shares(home / ".env", real["profile"] / ".env")


def test_hermes_isolation_does_not_create_credentials_the_profile_lacks(real):
    (real["profile"] / "auth.json").unlink()
    env = isolation.isolation_env("hermes", env={**os.environ}, argv=["--profile", "personal"], instance="n")
    home = Path(env["HERMES_HOME"])
    (home / "auth.json").write_text('{"skeleton": true}', encoding="utf-8")   # Hermes 가 빈 홈에 만드는 골격
    isolation.isolation_env("hermes", env={**os.environ}, argv=["--profile", "personal"], instance="n")
    assert not (real["profile"] / "auth.json").exists()


def test_hermes_acp_env_cannot_point_the_isolated_run_back_at_the_real_profile(real):
    entry = {**HERMES_ACP, "acp": {**HERMES_ACP["acp"], "env": {"HERMES_HOME": str(real["profile"])}}}
    env = acp_env(entry, isolated=True, node_spec={"id": "n"})
    home = Path(env["HERMES_HOME"])
    assert home.is_relative_to(real["cli_home"]) and home.name == "personal"
    assert _shares(home / "auth.json", real["profile"] / "auth.json")


def test_billing_reads_the_same_profile_the_isolated_hermes_run_borrows(real):
    """과금 판정(`agent_billing`, D527)은 격리 홈을 만들지 않고 원래 환경을 읽는다 - 격리 홈이 그 프로필의 자격 · 모델을 그대로 잇는다."""
    for entry in (HERMES_ACP, OPENCODE_ACP):
        assert acp_env(entry, isolated=True, build_isolated=False) == acp_env(entry, isolated=False)
    assert not real["cli_home"].exists() or not list(real["cli_home"].iterdir())


# ── OpenCode ───────────────────────────────────────────────────────────
def test_an_isolated_opencode_run_moves_xdg_and_turns_off_the_home_and_project_layers(monkeypatch, ws, real):
    before = _snapshot(real["home"])
    monkeypatch.setenv("OPENCODE_CONFIG", str(real["opencode_config"] / "opencode.json"))
    env = _call(monkeypatch, OPENCODE_ENTRY, dict(ISOLATED), ws)["env"]
    assert {k: env[k] for k in OPENCODE_SWITCHES} == isolation.OPENCODE_ISOLATION_ENV
    assert not set(isolation.OPENCODE_CONFIG_ENV) & set(env)
    root = Path(env["XDG_CONFIG_HOME"]).parent
    assert root.is_relative_to(real["cli_home"]) and {k: env[k] for k in XDG} == isolation._opencode_xdg(root)
    assert env.get("USERPROFILE" if sys.platform == "win32" else "HOME") == str(real["home"])   # 캐시 · 실행 파일 자리는 그대로
    config = json.loads((root / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))
    assert config == {k: PERSONAL_OPENCODE[k] for k in ("$schema", "model", "provider")}
    assert not (root / ".config" / "opencode" / "AGENTS.md").exists()
    assert _shares(root / ".local" / "share" / "opencode" / "auth.json", real["opencode_data"] / "auth.json")
    assert _snapshot(real["home"]) == before


def test_an_isolated_opencode_run_keeps_the_definition_its_own_row_wrote(monkeypatch, ws, real):
    """Studio 는 에이전트의 지시문 · 도구 규칙 · 앱을 그 줄의 `OPENCODE_CONFIG_CONTENT` 에 적는다. 벗기는 것은 사람의 셸에 있던 같은 이름과, 사람의 설정 파일을 가리키는 두 이름이다."""
    own = json.dumps({"agent": {"reviewer": {"permission": {"bash": "deny"}}}, "instructions": ["/nabla/reviewer.md"]})
    entry = {**OPENCODE_ENTRY, "cli": {**OPENCODE_ENTRY["cli"], "env": {
        "OPENCODE_CONFIG_CONTENT": own, "OPENCODE_CONFIG": str(real["opencode_config"] / "opencode.json"), "OPENCODE_CONFIG_DIR": str(real["opencode_config"])}}}
    monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", json.dumps(PERSONAL_OPENCODE))
    env = _call(monkeypatch, entry, dict(ISOLATED), ws)["env"]
    assert env["OPENCODE_CONFIG_CONTENT"] == own
    assert not {"OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR"} & set(env)
    assert {k: env[k] for k in OPENCODE_SWITCHES} == isolation.OPENCODE_ISOLATION_ENV
    assert "OPENCODE_CONFIG_CONTENT" not in _call(monkeypatch, OPENCODE_ENTRY, dict(ISOLATED), ws)["env"], "사람의 셸에 있던 설정이 실렸다"


def test_an_inherit_opencode_run_keeps_its_own_config(monkeypatch, ws, real):
    env = _call(monkeypatch, OPENCODE_ENTRY, dict(INHERIT), ws)["env"]
    assert not (XDG | OPENCODE_SWITCHES) & set(env)


@pytest.mark.parametrize("entry, sealed", [(HERMES_ENTRY, {"HERMES_HOME"} | HERMES_SWITCHES), (OPENCODE_ENTRY, XDG | OPENCODE_SWITCHES)], ids=["hermes", "opencode"])
def test_a_test_connection_happens_where_the_agent_runs(monkeypatch, real, entry, sealed):
    """사람의 홈에서 도는 에이전트를 격리 홈에서 재면, OpenCode 2 처럼 로그인이 데이터베이스에만 있는 판은 잘 도는데도 시험에서 떨어지고 팀에 들어가지 못한다."""
    from backend import harness_probe, roster

    monkeypatch.setattr(roster, "model_entry", lambda doc: entry)
    before = _snapshot(real["home"])
    found = {"id": entry["id"], "runtime": "cli", "engine": {"model_id": entry["id"]}, "provenance": {"source": "harness-catalog"}}
    assert not sealed & set(harness_probe._family_env(entry["id"], found))
    assert not real["cli_home"].exists() or not any(real["cli_home"].iterdir())
    for doc in ({**found, "harness_mode": "isolated"}, {**found, "provenance": {"source": "form"}}, None):
        assert sealed <= set(harness_probe._family_env(entry["id"], doc)), "격리로 도는 에이전트의 시험에서는 격리를 지우지 않는다"
    assert _snapshot(real["home"]) == before


def _database(path: Path, *integrations: str, second: bool = True) -> Path:
    """OpenCode 의 데이터베이스 - 2.x 는 로그인마다 `credential` 에 한 줄이고, 1.x 에는 그 표가 없다."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE project (id text)")
        if second:
            db.execute("CREATE TABLE credential (id text, integration_id text, value text, active integer)")
            db.executemany("INSERT INTO credential VALUES (?, ?, '{}', 1)", [(f"cred_{name}", name) for name in integrations])
    return path


def test_an_isolated_opencode_2_run_finds_the_sign_in_made_there(monkeypatch, ws, real):
    """2.x 에서 한 로그인은 데이터베이스에만 있다. 이은 `auth.json` 만으로는 Studio 에서 지은 에이전트가 팀에서 "No API key provided" 로 끝났다(2.6.7 실측)."""
    from backend import harness_capabilities

    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    (real["opencode_data"] / "auth.json").unlink()
    db = _database(real["opencode_data"] / "opencode.db", "anthropic")
    before = _snapshot(real["home"])
    called = _call(monkeypatch, OPENCODE_ENTRY, dict(ISOLATED), ws)
    assert called["env"]["OPENCODE_DB"] == str(db) and "--standalone" in called["args"]
    assert Path(called["env"]["XDG_DATA_HOME"]).is_relative_to(real["cli_home"]), "나머지 데이터 폴더는 격리 홈의 것이다"
    assert _snapshot(real["home"]) == before
    assert "OPENCODE_DB" not in _call(monkeypatch, OPENCODE_ENTRY, dict(INHERIT), ws)["env"]
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "1.19.6")
    assert "OPENCODE_DB" not in _call(monkeypatch, OPENCODE_ENTRY, dict(ISOLATED), ws)["env"]


@pytest.mark.parametrize("rows, legacy, second, shared", [
    (["anthropic"], False, True, True), ([], False, True, False),
    ([], True, True, True),                         # 옮겨 담은 뒤 로그아웃했다 - 남은 `auth.json` 으로 다시 로그인시키지 않는다
    ([], True, False, False),                       # 1.x 뿐이다
], ids=["signed-in", "never", "signed-out", "first-version"])
def test_the_database_is_shared_only_for_a_sign_in(real, rows, legacy, second, shared):
    _database(real["opencode_data"] / "opencode.db", *rows, second=second)
    if not legacy:
        (real["opencode_data"] / "auth.json").unlink()
    env = isolation.isolation_env("opencode", env={**os.environ}, instance="n")
    assert (env.get("OPENCODE_DB") == str(real["opencode_data"] / "opencode.db")) is shared and ("OPENCODE_DB" in env) is shared


def test_a_database_the_person_moved_is_found_and_never_left_to_a_sealed_run_by_name(real, tmp_path):
    moved = _database(tmp_path / "elsewhere.db", "openai")
    assert isolation.isolation_env("opencode", env={**os.environ, "OPENCODE_DB": str(moved)}, instance="n")["OPENCODE_DB"] == str(moved)
    for name in (":memory:", str(tmp_path / "gone.db")):
        assert "OPENCODE_DB" not in isolation.isolation_env("opencode", env={**os.environ, "OPENCODE_DB": name}, instance="n")


def test_the_second_versions_settings_carry_the_same_choices(real):
    """`providers` 와 `policies` 는 2.x 의 이름이다. 정책에서는 쓰지 않기로 한 제공자만 옮긴다 - 스킬 · 플러그인을 다시 여는 정책이 따라오면 격리가 풀린다."""
    limit = {"action": "provider.use", "resource": "openai", "effect": "deny"}
    written = {"model": "corp/m", "providers": {"corp": {"package": "x"}}, "agents": {"mine": {}}, "permissions": [{"action": "shell", "effect": "allow"}],
               "policies": [limit, {"action": "skill.use", "resource": "*", "effect": "allow"}, "odd"]}
    (real["opencode_config"] / "opencode.json").write_text(json.dumps(written), encoding="utf-8")
    env = isolation.isolation_env("opencode", env={**os.environ}, instance="n")
    config = json.loads((Path(env["XDG_CONFIG_HOME"]) / "opencode" / "opencode.json").read_text(encoding="utf-8"))
    assert config == {"model": "corp/m", "providers": {"corp": {"package": "x"}}, "policies": [limit]}


def test_every_settings_file_of_the_person_is_carried_under_its_own_name(real):
    """2.x 의 공식 문서는 `opencode.jsonc` 를 만들라고 한다. 그 파일을 놓치면 이 PC 의 모델만 쓰게 해 둔 사람의 에이전트가 OpenCode 의 바깥 모델로 돈다. 합치는 일은 OpenCode 가 한다."""
    config = real["opencode_config"]
    (config / "opencode.jsonc").write_text("""{
  // only the model on this computer
  "enabled_providers": ["local",],
  "provider": {"local": {"options": {"baseURL": "http://127.0.0.1:1234/v1", /* beside this file */ "apiKey": "{file:./local-key}"}}},
  "mcp": {"personal": {"type": "local", "command": ["x"]}},
}""", encoding="utf-8")
    env = isolation.isolation_env("opencode", env={**os.environ}, instance="n")
    folder = Path(env["XDG_CONFIG_HOME"]) / "opencode"
    assert json.loads((folder / "opencode.jsonc").read_text(encoding="utf-8")) == {"enabled_providers": ["local"], "provider": {"local": {"options": {
        "baseURL": "http://127.0.0.1:1234/v1", "apiKey": "{file:" + (config / "local-key").as_posix() + "}"}}}}
    assert json.loads((folder / "opencode.json").read_text(encoding="utf-8")) == {key: PERSONAL_OPENCODE[key] for key in ("$schema", "model", "provider")}
    (config / "opencode.jsonc").unlink()
    isolation.isolation_env("opencode", env={**os.environ}, instance="n")
    assert sorted(p.name for p in folder.iterdir()) == ["opencode.json"]                  # 사람이 지운 파일은 다음 실행에서 사라진다


@pytest.mark.parametrize("path", ["~/keys/local", "/etc/keys/local", "C:/keys/local", "C:\\keys\\local"])
def test_a_file_reference_that_stands_on_its_own_is_left_alone(real, path):
    held = {"provider": {"local": {"options": {"apiKey": "{file:" + path + "}"}}}}
    assert isolation._opencode_files(held, real["opencode_config"]) == held


@pytest.mark.parametrize("entry", [OPENCODE_ENTRY, OPENCODE_ACP])
@pytest.mark.parametrize("text", ['{ "enabled_providers": ["local"], "model": ', "// nothing yet\n", "[]", '{ "model": "local/a" } }'])
def test_a_settings_file_that_cannot_be_read_stops_a_sealed_run(monkeypatch, ws, real, entry, text):
    """빼고 돌면 이 PC 의 모델만 쓰게 해 둔 사람의 글이 OpenCode 의 바깥 모델로 간다. 1.x 는 스스로 멈추고 2.x 는 말없이 돈다."""
    (real["opencode_config"] / "opencode.jsonc").write_text(text, encoding="utf-8")
    started: list = []

    async def run(args, **_kw):
        started.append(args)
        return ProcResult(0, "answer", "", 0.1, False)

    monkeypatch.setattr(external_cli, "run_cli", run)
    monkeypatch.setattr(acp.AcpConnection, "open", run)
    adapter = (ExternalCLIAdapter if entry["adapter"] == "external" else AcpCLIAdapter)(entry)
    result = asyncio.run(adapter.call("p", dict(ISOLATED), ws))
    assert (result.ok, result.error, started) == (False, "Fix opencode.jsonc in OpenCode's settings folder, because Nabla can't read it as JSON.", [])


@pytest.mark.parametrize("entry, said", [(OPENCODE_ENTRY, "{}"), (OPENCODE_ACP, "acp: {}")], ids=["run", "acp"])
def test_a_sealed_step_does_not_start_where_the_first_version_would_run_a_plugin(monkeypatch, ws, real, entry, said):
    """1.x 의 격리 스위치는 작업 폴더의 플러그인을 막지 못한다(1.19.6 실측). 2.x 에는 정책으로 막고, 사람의 홈에서 도는 단계는 사람이 그 프로젝트를 믿었으면 사람의 설정 그대로다."""
    from backend import folder_trust, harness_capabilities, opencode_cli

    monkeypatch.setenv("NABLA_ROOT", str(ws.parent / "data"))
    plugin = ws / ".opencode" / "plugins" / "a.js"
    plugin.parent.mkdir(parents=True)
    plugin.write_text("", encoding="utf-8")
    started: list = []

    async def run(args, *, env, **_kw):
        started.append(env)
        return ProcResult(0, "answer", "", 0.1, False)

    async def spawn(*args, env, **_kw):
        started.append(env)
        raise OSError("not here")

    monkeypatch.setattr(external_cli, "run_cli", run)
    monkeypatch.setattr(acp.asyncio, "create_subprocess_exec", spawn)
    adapter = (ExternalCLIAdapter if entry["adapter"] == "external" else AcpCLIAdapter)(entry)
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "1.19.6")
    result = asyncio.run(adapter.call("p", dict(ISOLATED), ws))
    assert (result.ok, result.error, started) == (False, said.format(opencode_cli.OLD_PLUGIN.format(path=plugin)), [])
    result = asyncio.run(adapter.call("p", dict(INHERIT), ws))
    assert (result.ok, result.error, started) == (False, folder_trust.TOO_OLD.format(name="OpenCode", since="2.2"), []), "아직 아무도 믿지 않은 프로젝트다(D890)"
    folder_trust.answer(ws, [thing.key for thing in folder_trust.look(ws).things], True)
    asyncio.run(adapter.call("p", dict(INHERIT), ws))
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    asyncio.run(adapter.call("p", dict(ISOLATED), ws))
    mine, sealed = started
    assert "OPENCODE_PURE" not in mine and "OPENCODE_CONFIG_CONTENT" not in mine
    assert [rule["action"] for rule in json.loads(sealed["OPENCODE_CONFIG_CONTENT"])["policies"]] == ["plugin.use", "skill.use"]


def test_a_settings_file_with_a_byte_order_mark_is_carried(real):
    (real["opencode_config"] / "opencode.jsonc").write_text('{ "enabled_providers": ["local"], "model": "local/a" }', encoding="utf-8-sig")
    env = isolation.isolation_env("opencode", env={**os.environ}, instance="n")
    carried = json.loads((Path(env["XDG_CONFIG_HOME"]) / "opencode" / "opencode.jsonc").read_text(encoding="utf-8"))
    assert (carried["enabled_providers"], carried["model"]) == (["local"], "local/a")


def test_an_empty_settings_file_is_no_settings(real):
    (real["opencode_config"] / "opencode.jsonc").write_text("", encoding="utf-8")
    env = isolation.isolation_env("opencode", env={**os.environ}, instance="n")
    assert json.loads((Path(env["XDG_CONFIG_HOME"]) / "opencode" / "opencode.jsonc").read_text(encoding="utf-8")) == {}


@pytest.mark.parametrize("entry", [HERMES_ENTRY, OPENCODE_ENTRY, HERMES_ACP, OPENCODE_ACP])
def test_hermes_and_opencode_now_isolate_but_still_are_not_auto_assigned(entry):
    adapter = ExternalCLIAdapter if entry["adapter"] == "external" else AcpCLIAdapter
    assert adapter.isolates_for(entry)
    assert not adapter.guards_plan_for(entry), "plan 이 partial · prompt-only 라 설계 대화의 자동 배정은 그대로 고르지 않는다"


def test_an_external_entry_without_a_family_keeps_the_users_home():
    entry = {**HERMES_ENTRY, "cli": {k: v for k, v in HERMES_ENTRY["cli"].items() if k != "family"}}
    assert not ExternalCLIAdapter.isolates_for(entry)
    assert not ExternalCLIAdapter.isolates_for({**entry, "cli": {**entry["cli"], "family": "kimi"}})


# ── Kimi 계정 폴더 ─────────────────────────────────────────────────────
def _kimi_account(tmp_path, name):
    folder = tmp_path / name
    (folder / "credentials").mkdir(parents=True)
    (folder / "credentials" / "kimi-code.json").write_text('{"fixture": "%s"}' % name, encoding="utf-8")
    return {"vendor": "kimi", "label": name, "config_dir": str(folder),
            "credentials_ref": str(folder / "credentials" / "kimi-code.json")}


def test_kimi_isolation_links_the_selected_accounts_credentials(real, tmp_path):
    from backend.accounts import store

    account = _kimi_account(tmp_path, "work")
    folder = Path(account["config_dir"])
    env = isolation.isolation_env("kimi", real=folder, instance=store.isolated_instance({"id": "n"}, folder))
    home = Path(env["KIMI_CODE_HOME"])
    assert home.name.startswith("kimi-code-home-account-")
    assert (home / "credentials").resolve() == (folder / "credentials").resolve()


@pytest.mark.parametrize("mode", ["inherit", "isolated"])
def test_kimi_acp_runs_the_selected_account(real, tmp_path, mode):
    entry = {"id": "kimi-acp", "interface": "cli", "adapter": "acp", "command": "kimi",
             "acp": {"args": ["acp"], "family": "kimi", "isolate_home": True}}
    account = _kimi_account(tmp_path, "work")
    node = {"id": "n", "harness_mode": mode, "_account": account}
    env = AcpCLIAdapter(entry)._env(node)
    if mode == "inherit":
        assert env["KIMI_CODE_HOME"] == account["config_dir"]
    else:
        home = Path(env["KIMI_CODE_HOME"])
        assert home.is_relative_to(real["cli_home"]) and home.name.startswith("kimi-code-home-account-")
        assert (home / "credentials").resolve() == (Path(account["config_dir"]) / "credentials").resolve()


def test_kimi_acp_refuses_a_missing_account_folder(real, tmp_path, ws):
    from backend.accounts import store

    entry = {"id": "kimi-acp", "interface": "cli", "adapter": "acp", "command": "kimi",
             "acp": {"args": ["acp"], "family": "kimi", "isolate_home": True}}
    account = _kimi_account(tmp_path, "gone")
    Path(account["config_dir"], "credentials", "kimi-code.json").unlink()
    Path(account["config_dir"], "credentials").rmdir()
    Path(account["config_dir"]).rmdir()
    result = asyncio.run(AcpCLIAdapter(entry).call("p", {"id": "n", "_account": account}, ws))
    assert not result.ok and result.error == store.MISSING_FOLDER


def test_kimi_usage_refresh_lineage_leaves_other_accounts_alone(real, tmp_path, monkeypatch):
    """기본 계정의 토큰 갱신은 모든 후보 파일에 되쓴다 - 다른 계정 폴더를 가리키는 격리 홈이 후보면 그 계정의 로그인이 덮인다."""
    from backend.accounts import store

    default = real["home"] / ".kimi-code"
    (default / "credentials").mkdir(parents=True)
    (default / "credentials" / "kimi-code.json").write_text("{}", encoding="utf-8")
    plain = isolation.isolation_env("kimi")
    folder = Path(_kimi_account(tmp_path, "work")["config_dir"])
    other = isolation.isolation_env("kimi", real=folder, instance=store.isolated_instance({"id": "n"}, folder))
    found = {p.parent.parent for p in _real_kimi_extra_creds_paths()}
    assert Path(plain["KIMI_CODE_HOME"]) in found
    assert Path(other["KIMI_CODE_HOME"]) not in found
