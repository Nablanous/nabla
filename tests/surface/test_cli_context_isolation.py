"""D52/D71 컨텍스트 차단 플래그 3종 잠금 — argv 단언만 한다.

AGENTS.md 불변식 7 의 **2차 방어선**이 여기 걸린다. 1차는 스크래치 워크스페이스(cwd 를
홈 트리 밖으로 빼는 것)인데, `shared_workspace`(사용자 repo 를 그대로 cwd 로 쓰는 실행)
에서는 1차가 성립하지 않는다 — 그때 남는 건 이 플래그들뿐이다.

  claude  `--setting-sources user`       (D52, 2026-07-31 실측 — user 소스만 남긴다)
  codex   `-c project_doc_max_bytes=0`   (D52, 2026-07-31 실측 — 프로젝트 AGENTS.md 본문 차단)
  kimi    `--skills-dir <빈 dir>`         (D71, 2026-08-03 실측 — 자동 발견 대체)
  grok    `HOME=<격리 dir>`               (D89, 2026-08-12 실측 — 벤더 호환 계층 차단)
          ⚠️ grok 만 **플래그가 아니라 환경변수**다. argv 를 봐서는 안 보이므로 env 를 단언한다.
  claude  `--safe-mode` 는 **쓰지 않는다** — 우리가 격리 dir 에 심는 role md 까지 꺼져
          D16 네이티브 주입이 죽는다(D52 본문의 경고).

왜 새로 만들었나: 2026-08-10 기준 `tests/` 전체에서 이 세 문자열의 grep 결과가 **0** 이었다.
리팩터로 한 줄이 빠져도 스위트가 초록이고, D20 누수는 "증류 페이지에 개인 위키링크가 생겨서"
발각된 종류라 회귀가 나면 몇 주 조용히 샌다. 그래서 실패 신호를 여기 심는다.

실 서브프로세스는 안 띄운다 — 각 어댑터 네임스페이스의 `run_cli` 를 monkeypatch 해서 argv 만
가로챈다(tests/test_permission_axis.py · test_new_cli_adapters.py 와 같은 관례).

D111(S8)부터 이 파일은 **격리 모드**(`harness_mode: isolated`)의 것이다. 열한 건 전부 `harness_mode` 픽스처로
두 번 돈다 — 명시한 `isolated` 와 키 없음(옛 팀·raw 노드·프로브)이 같은 argv·env 를 내야 한다. 상속 모드의
반대 단언은 `tests/surface/test_harness_inherit_flags.py` 에 있다.
"""
from __future__ import annotations

import asyncio
import json
import ntpath
import threading
import tomllib
from pathlib import Path

import pytest

from backend.executor.adapters import antigravity_cli, claude_cli, codex_cli, grok_cli, grok_settings, isolation, kimi_cli
from backend.executor.adapters.antigravity_cli import AntigravityCLIAdapter
from backend.executor.adapters.base import PERMISSIONS
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.codex_cli import CodexCLIAdapter
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.adapters.kimi_cli import KimiCLIAdapter
from backend.executor.adapters.isolation import isolated_codex_skill_config
from backend import harness_probe

CLAUDE_ENTRY = {"id": "claude-code", "interface": "cli", "command": "claude"}
CODEX_ENTRY = {"id": "codex", "interface": "cli", "command": "codex"}
KIMI_ENTRY = {"id": "kimi", "interface": "cli", "command": "kimi",
              "supports_session": False}
GROK_ENTRY = {"id": "grok-cli", "interface": "cli", "command": "grok",
              "supports_session": False}

# 단일 json 모드 / stream-json 모드 각각이 파싱을 통과하는 최소 stdout.
# 파싱 결과 자체는 이 파일의 관심사가 아니지만, ok=False 로 떨어지면 실패 원인이
# argv 인지 파싱인지 헷갈린다 — 정상 경로로 통과시켜 두고 argv 만 본다.
_CLAUDE_JSON = json.dumps({"result": "x", "usage": {}})
_CLAUDE_STREAM = json.dumps({"type": "result", "result": "x", "usage": {}})
_KIMI_STREAM = json.dumps({"role": "assistant", "content": [{"type": "text", "text": "PONG"}]})
_GROK_JSON = json.dumps({"text": "x", "usage": {}})


@pytest.mark.parametrize("module,adapter,entry,stdout,lastmsg", [
    (claude_cli, ClaudeCLIAdapter, CLAUDE_ENTRY, _CLAUDE_JSON, False),
    (codex_cli, CodexCLIAdapter, CODEX_ENTRY, "", True),
    (kimi_cli, KimiCLIAdapter, KIMI_ENTRY, _KIMI_STREAM, False),
    (grok_cli, GrokCLIAdapter, GROK_ENTRY, _GROK_JSON, False),
    (antigravity_cli, AntigravityCLIAdapter,
     {"id": "agy", "interface": "cli", "command": "agy"}, "ISOLATED", False),
])
def test_first_cli_home_repair_keeps_the_event_loop_responsive(
        tmp_path, monkeypatch, module, adapter, entry, stdout, lastmsg):
    from backend import private_paths

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "fake-profile"))
    monkeypatch.setattr(module, "run_cli", _cap({}, stdout=stdout, write_lastmsg=lastmsg))
    protect = private_paths.private_directory
    repairs = []

    async def run():
        loop = asyncio.get_running_loop()
        event_loop_thread = threading.get_ident()

        def repair(path, **kwargs):
            repairs.append(path)
            assert threading.get_ident() != event_loop_thread
            heartbeat = threading.Event()
            loop.call_soon_threadsafe(heartbeat.set)
            assert heartbeat.wait(2), "CLI home repair blocked the event loop"
            return protect(path, **kwargs)

        monkeypatch.setattr(private_paths, "private_directory", repair)
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        await adapter(entry).call("synthetic probe", {"id": "n", "harness_mode": "isolated"}, workspace)

    asyncio.run(run())
    assert len(repairs) == 1


def test_inherited_claude_usage_cursor_preparation_runs_off_the_event_loop(tmp_path, monkeypatch):
    from backend import private_paths

    output = json.dumps({"result": "ok", "session_id": "00000000-0000-4000-8000-000000000029", "usage": {
        "input_tokens": 1, "output_tokens": 2}, "modelUsage": {
        "synthetic-model": {"inputTokens": 1, "outputTokens": 2}}})
    monkeypatch.setattr(claude_cli, "run_cli", _cap({}, stdout=output))
    protect = private_paths.private_directory
    threads = []
    event_loop_thread = threading.get_ident()

    def repair(path, **kwargs):
        threads.append(threading.get_ident())
        return protect(path, **kwargs)

    monkeypatch.setattr(private_paths, "private_directory", repair)
    result = asyncio.run(ClaudeCLIAdapter({**CLAUDE_ENTRY, "supports_session": True}).call(
        "synthetic probe", {"id": "n", "harness_mode": "inherit", "memory": "session"}, tmp_path))
    assert result.ok
    assert threads and event_loop_thread not in threads


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    """격리 홈을 tmp 로 — 실홈(.cli-home) 오염 방지."""
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))


@pytest.fixture(params=["isolated", None], ids=["isolated", "unset"])
def harness_mode(request):
    """격리 모드의 두 표기 — 명시(`isolated`)와 키 없음. 둘이 갈리면 상속 갈래가 격리 갈래를 건드린 것이다(D111)."""
    return request.param


def _n(mode, **extra):
    d = {"id": "n", **extra}
    if mode:
        d["harness_mode"] = mode
    return d


@pytest.fixture
def ws(tmp_path):
    """노드 워크스페이스. 격리 홈과 **다른 트리**에 둔다 — kimi 의 빈 skills dir 이
    워크스페이스가 아니라 격리 홈 안에 생기는지 볼 수 있어야 한다."""
    d = tmp_path / "ws"
    d.mkdir()
    return d


def _cap(captured, *, stdout="", write_lastmsg=False):
    """argv·env 를 뜨는 가짜 run_cli. `-o` 가 있으면 codex 처럼 최종 메시지 파일도 남긴다."""
    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        captured["args"] = list(args)
        captured["env"] = dict(env)
        if write_lastmsg and "-o" in args:
            Path(args[args.index("-o") + 1]).write_text("OK", encoding="utf-8")
        return ProcResult(0, stdout, "", 0.1, False)

    return _run


def _sub(seq: list[str], want: list[str]) -> bool:
    """`want` 가 `seq` 의 **연속** 부분열인가.

    `"-c" in args and "project_doc_max_bytes=0" in args` 로 재면 안 된다 — codex 는
    effort 도 `-c model_reasoning_effort=...` 로 실어서 `-c` 가 여러 개다. 값이 다른
    `-c` 에 붙어 있어도 통과해 버린다.
    """
    return any(seq[i:i + len(want)] == want for i in range(len(seq)))


@pytest.mark.parametrize("declared", [False, True])
async def test_codex_probe_applies_adapter_isolation_to_each_invocation(monkeypatch, sealed_home, ws, declared):
    skill = sealed_home / ".agents" / "skills" / "fixture" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.touch()
    probe_ws = ws / "probe"
    probe_ws.mkdir()
    adapter, probe = {}, {}
    monkeypatch.setattr(codex_cli, "run_cli", _cap(adapter, write_lastmsg=True))
    monkeypatch.setattr(harness_probe, "run_cli", _cap(probe, stdout="OK", write_lastmsg=True))

    await CodexCLIAdapter(CODEX_ENTRY).call("p", _n("isolated"), ws)
    runner = harness_probe._Runner("codex", "codex", probe_ws)
    tail = ["exec", "--", "{prompt}"] if declared else harness_probe.FAMILIES["codex"]["headless"][0]
    ok, _, _ = await runner.run(tail, prompt="p", want="OK", label="headless",
                                fmt="text" if declared else "codex-outfile")

    assert ok
    assert probe["env"]["CODEX_HOME"] == adapter["env"]["CODEX_HOME"]
    for flag in ("project_doc_max_bytes=0", "features.skip_host_skill_discovery=true", isolated_codex_skill_config()):
        assert _sub(adapter["args"], ["-c", flag]) and _sub(probe["args"], ["-c", flag])
    assert "--ignore-user-config" in probe["args"]
    assert str(sealed_home) not in str(runner.attempts)
    if declared:
        assert probe["args"][-2:] == ["--", "p"]


# ── ① claude: --setting-sources user ─────────────────────────────────
@pytest.mark.parametrize("perm", PERMISSIONS)
@pytest.mark.parametrize("streaming", [False, True])
def test_claude_pins_setting_sources_to_user(monkeypatch, ws, perm, streaming, harness_mode):
    """세 권한 단 × 스트리밍 여부 어디서도 빠지면 안 된다.

    권한/스트리밍 분기 안으로 플래그가 굴러들어가는 게 현실적인 회귀 모양이라
    두 축을 다 돈다(플래그 자체는 지금 static base 리스트에 있다).
    """
    cap: dict = {}
    monkeypatch.setattr(claude_cli, "run_cli",
                        _cap(cap, stdout=_CLAUDE_STREAM if streaming else _CLAUDE_JSON))
    asyncio.run(ClaudeCLIAdapter(CLAUDE_ENTRY).call(
        "p", _n(harness_mode), ws, permission=perm,
        on_progress=(lambda _ev: None) if streaming else None))
    a = cap["args"]
    assert _sub(a, ["--setting-sources", "user"]), a
    # 소스가 하나여야 의미가 있다 — project/local 이 함께 실리면 차단이 무의미하다
    assert a.count("--setting-sources") == 1, a


def test_claude_setting_sources_survives_full_option_load(monkeypatch, ws, harness_mode):
    """role md · system prompt · submodel · effort · 세션까지 다 얹은 경로에서도 유지."""
    cap: dict = {}
    monkeypatch.setattr(claude_cli, "run_cli", _cap(cap, stdout=_CLAUDE_JSON))
    node = _n(harness_mode, model={"submodel": "claude-opus-5"}, effort="high", memory="session")
    asyncio.run(ClaudeCLIAdapter(CLAUDE_ENTRY).call(
        "p", node, ws, context_md="ROLE", system_prompt="SYS"))
    assert _sub(cap["args"], ["--setting-sources", "user"]), cap["args"]


# ── ② claude: --safe-mode 는 쓰지 않는다 ──────────────────────────────
@pytest.mark.parametrize("perm", PERMISSIONS)
def test_claude_never_uses_safe_mode(monkeypatch, ws, perm, harness_mode):
    """`--safe-mode` 는 컨텍스트를 더 조이는 게 아니라 **우리 것까지 끈다**.

    격리 dir 의 CLAUDE.md(=house_rules+role+soul, D16 네이티브 주입)가 user 소스라
    같이 꺼진다 — 그러면 노드가 역할 없이 돈다. 차단을 강화하려다 이 플래그를 집어드는
    게 자연스러운 실수라, 명시적으로 못 박는다(D52 본문 경고).
    """
    cap: dict = {}
    monkeypatch.setattr(claude_cli, "run_cli", _cap(cap, stdout=_CLAUDE_JSON))
    asyncio.run(ClaudeCLIAdapter(CLAUDE_ENTRY).call(
        "p", _n(harness_mode), ws, permission=perm, context_md="ROLE"))
    assert "--safe-mode" not in cap["args"], cap["args"]


def test_claude_keeps_strict_mcp_config(monkeypatch, ws, harness_mode):
    """같은 계열의 차단 레버 — 지우면 개인 `~/.claude.json` 의 MCP 서버들이
    `--dangerously-skip-permissions` 로 도는 노드에 붙는다(어댑터 주석의 경고)."""
    cap: dict = {}
    monkeypatch.setattr(claude_cli, "run_cli", _cap(cap, stdout=_CLAUDE_JSON))
    asyncio.run(ClaudeCLIAdapter(CLAUDE_ENTRY).call("p", _n(harness_mode), ws))
    assert "--strict-mcp-config" in cap["args"], cap["args"]


# ── ③ codex: -c project_doc_max_bytes=0 ──────────────────────────────
@pytest.mark.parametrize("perm", PERMISSIONS)
@pytest.mark.usefixtures("sealed_home")      # 격리 모드 Codex 는 홈의 `auth.json` 을 링크/복사한다 - 원본이 이 기계의 실홈이면 안 된다
def test_codex_zeroes_project_doc_max_bytes(monkeypatch, ws, perm, harness_mode):
    """`--ignore-user-config` 는 개인 `~/.codex` 만 막는다 — cwd 의 프로젝트 AGENTS.md 는
    이 값이 0 이어야 본문이 안 읽힌다(2026-07-31 실측)."""
    cap: dict = {}
    monkeypatch.setattr(codex_cli, "run_cli", _cap(cap, write_lastmsg=True))
    asyncio.run(CodexCLIAdapter(CODEX_ENTRY).call(
        "p", _n(harness_mode), ws, permission=perm))
    a = cap["args"]
    assert _sub(a, ["-c", "project_doc_max_bytes=0"]), a
    assert _sub(a, ["-c", "features.skip_host_skill_discovery=true"]), a
    assert "--ignore-user-config" in a, a  # 개인 config 차단은 별개 레버 — 둘 다 있어야 한다


@pytest.mark.usefixtures("sealed_home")
def test_codex_project_doc_flag_not_shadowed_by_effort(monkeypatch, ws, harness_mode):
    """effort 도 `-c` 로 실린다. 두 오버라이드가 섞여도 값이 짝을 잃으면 안 된다."""
    cap: dict = {}
    monkeypatch.setattr(codex_cli, "run_cli", _cap(cap, write_lastmsg=True))
    node = _n(harness_mode, effort="high", model={"submodel": "gpt-5.2-codex"})
    asyncio.run(CodexCLIAdapter(CODEX_ENTRY).call(
        "p", node, ws, context_md="ROLE", system_prompt="SYS"))
    a = cap["args"]
    assert _sub(a, ["-c", "project_doc_max_bytes=0"]), a
    assert _sub(a, ["-c", "model_reasoning_effort=high"]), a


def test_codex_disables_real_home_skills_without_reading_or_mutating_them(monkeypatch, tmp_path, ws, harness_mode):
    real_home = tmp_path / "real-home"
    skill = real_home / ".agents" / "skills" / "personal" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("PRIVATE INSTRUCTIONS", encoding="utf-8")
    monkeypatch.setattr(Path, "home", staticmethod(lambda: real_home))
    cap = {}
    monkeypatch.setattr(codex_cli, "run_cli", _cap(cap, write_lastmsg=True))
    asyncio.run(CodexCLIAdapter(CODEX_ENTRY).call("p", _n(harness_mode), ws))
    config = next(value for value in cap["args"] if value.startswith("skills.config="))
    entries = tomllib.loads(config)["skills"]["config"]
    assert entries == [{"path": skill.as_posix(), "enabled": False}]
    assert "PRIVATE INSTRUCTIONS" not in " ".join(cap["args"])
    assert skill.read_text(encoding="utf-8") == "PRIVATE INSTRUCTIONS"


def test_codex_empty_skill_catalog_has_valid_empty_override(tmp_path):
    assert tomllib.loads(isolated_codex_skill_config(tmp_path)) == {"skills": {"config": []}}


def test_antigravity_isolated_home_carries_the_sign_in_and_nothing_personal(monkeypatch, tmp_path):
    """agy 1.6 은 로그인을 OS 의 저장소에 두고, 홈에 빈 표식이 있을 때만 그것을 본다 - 표식이 없으면 격리 노드가 60초를 기다리다 실패한다."""
    monkeypatch.setattr(isolation, "cli_home_root", lambda: tmp_path / "homes")
    real = tmp_path / "me" / ".gemini" / "antigravity-cli"
    for rel in ("installation_id", "cache/onboarding.json", "brain/plan.md", "knowledge/note.md", "conversations/talk.pb"):
        (real / rel).parent.mkdir(parents=True, exist_ok=True)
        (real / rel).write_text("x", encoding="utf-8")
    marker = real.parent / "antigravity-unified-session"
    marker.touch()
    gemini = isolation.isolated_antigravity_home(real) / ".gemini"
    assert {p.relative_to(gemini).as_posix() for p in gemini.rglob("*") if p.is_file()} == {
        marker.name, "antigravity-cli/installation_id", "antigravity-cli/cache/onboarding.json"}
    marker.unlink()                                            # 로그인이 토큰 파일로 돌아갔다
    isolation.isolated_antigravity_home(real)
    assert not (gemini / marker.name).exists()


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_antigravity_isolates_windows_home_variables_only_on_windows(monkeypatch, ws, harness_mode, platform):
    cap = {}
    monkeypatch.setattr("sys.platform", platform)
    monkeypatch.setattr(antigravity_cli, "run_cli", _cap(cap, stdout="ISOLATED"))
    for key in ("USERPROFILE", "HOMEDRIVE", "HOMEPATH"):
        monkeypatch.setenv(key, "ORIGINAL_" + key)
    asyncio.run(AntigravityCLIAdapter({"id": "antigravity", "command": "agy"}).call(
        "p", _n(harness_mode), ws))
    env = cap["env"]
    assert Path(env["HOME"]).is_dir()
    if platform == "win32":
        assert env["USERPROFILE"] == env["HOME"]
        assert (env["HOMEDRIVE"], env["HOMEPATH"]) == ntpath.splitdrive(env["HOME"])
    else:
        for key in ("USERPROFILE", "HOMEDRIVE", "HOMEPATH"):
            assert env[key] == "ORIGINAL_" + key


# ── ④ kimi: --skills-dir <빈 dir> ────────────────────────────────────
def _kimi_cap(captured):
    """kimi 의 빈 skills dir 은 호출별 홈 안에 생기고 `finally` 의 rmtree 로 사라진다 —
    call 이 끝난 뒤엔 stat 할 수 없다. 그래서 서브프로세스 시점의 상태를 여기서 떠 둔다."""
    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        a = list(args)
        captured["args"] = a
        captured["env"] = dict(env)
        if "--skills-dir" in a:
            sd = Path(a[a.index("--skills-dir") + 1])
            captured["skills_dir"] = sd
            captured["skills_is_dir"] = sd.is_dir()
            captured["skills_entries"] = (
                sorted(p.name for p in sd.iterdir()) if sd.is_dir() else None)
        return ProcResult(0, _KIMI_STREAM, "", 0.1, False)

    return _run


@pytest.mark.parametrize("perm", PERMISSIONS)
def test_kimi_points_skills_dir_at_empty_dir(monkeypatch, ws, perm, harness_mode):
    """`--skills-dir` 은 "지정 dir 을 쓰고 **자동 발견(user·project)을 대신한다**" 는 뜻이라
    (2026-08-03 `kimi --help` 실측) 빈 dir 을 주면 발견이 꺼진다.

    그래서 '플래그가 있다' 만으로는 부족하다 — 가리키는 dir 이 **실제로 존재하고 비어
    있어야** 차단이 성립한다. 스킬이 하나라도 들어간 dir 을 주면 그건 차단이 아니라 주입이다.
    """
    cap: dict = {}
    monkeypatch.setattr(kimi_cli, "run_cli", _kimi_cap(cap))
    res = asyncio.run(KimiCLIAdapter(KIMI_ENTRY).call(
        "p", _n(harness_mode), ws, permission=perm))
    assert res.ok
    a = cap["args"]
    assert "--skills-dir" in a, a
    assert cap["skills_is_dir"] is True, cap.get("skills_dir")
    assert cap["skills_entries"] == [], cap["skills_entries"]


def test_kimi_skills_dir_is_outside_workspace(monkeypatch, ws, harness_mode):
    """빈 dir 은 격리 홈(KIMI_CODE_HOME) 안에 있어야 한다.

    워크스페이스 안에 만들면 검증 노드와 구현 노드가 같은 워크스페이스를 쓰는 kimi 특성상
    (AGENTS.md 불변식 7) **코더가 자기 검증자의 스킬 dir 을 편집할 수 있다** — 차단 장치가
    도리어 주입 통로가 된다. 부산물로 사용자 repo 를 더럽히는 문제도 함께 막힌다.
    """
    cap: dict = {}
    monkeypatch.setattr(kimi_cli, "run_cli", _kimi_cap(cap))
    asyncio.run(KimiCLIAdapter(KIMI_ENTRY).call(
        "p", _n(harness_mode), ws, context_md="ROLE", system_prompt="SYS"))
    # 플래그 부재를 KeyError 로 터뜨리지 않는다 — 실패 원인이 '위치'인지 '부재'인지 읽혀야 한다
    assert "--skills-dir" in cap["args"], cap["args"]
    sd, home = cap["skills_dir"], Path(cap["env"]["KIMI_CODE_HOME"])
    assert home in sd.parents, (sd, home)
    assert ws not in sd.parents and sd != ws, (sd, ws)


# ── ⑤ grok: HOME 격리 ────────────────────────────────────────────────
@pytest.mark.parametrize("perm", PERMISSIONS)
def test_grok_isolates_shell_home(monkeypatch, ws, perm, harness_mode):
    """grok 은 `~/.claude/*` 를 **HOME 기준으로** 읽는다 — GROK_HOME 만으로는 안 막힌다.

    2026-08-12 실측(nabla 가 실제로 쓰던 격리 홈, `grok inspect`):
        Project Instructions  └ ~/.claude/CLAUDE.md (global, ~7824 tokens) [claude]
        Permissions           └ Source: ~/.claude/settings.local.json  (64 loaded)
        Skills (62) · MCP Servers (1) └ mirra (stdio) ~/.claude.json [claude]
    이 전부가 `--permission-mode bypassPermissions` 로 도는 노드에 붙어 있었다.
    같은 실측에서 `[compat.claude] rules=false` 도 `GROK_CLAUDE_*_ENABLED` 도 CLAUDE.md 를
    **못 막았고**, HOME 격리만 넷을 한꺼번에 막았다.

    `clean_env()` 는 os.environ 사본이라, 어댑터가 덮지 않으면 실홈이 그대로 상속된다 —
    그래서 "실홈과 다르다"까지 봐야 한다(키 존재만 보면 상속분이 그대로 통과한다).
    """
    cap: dict = {}
    monkeypatch.setenv("HOME", "/home/nobody-real")
    monkeypatch.setattr(grok_cli, "run_cli", _cap(cap, stdout=_GROK_JSON))
    res = asyncio.run(GrokCLIAdapter(GROK_ENTRY).call(
        "p", _n(harness_mode), ws, permission=perm))
    assert res.ok
    home = Path(cap["env"]["HOME"])
    assert str(home) != "/home/nobody-real", cap["env"]["HOME"]
    assert home.is_dir(), home
    # 격리 dir 은 워크스페이스 밖이어야 한다 — 안에 두면 노드가 자기 격리막을 편집할 수 있다
    assert ws not in home.parents and home != ws, (home, ws)
    # 개인 컨텍스트가 딸려올 통로가 하나도 없어야 한다
    for leak in (".claude", ".claude.json", ".cursor", "CLAUDE.md"):
        assert not (home / leak).exists(), (home / leak)


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_grok_isolates_windows_home_variables_only_on_windows(monkeypatch, ws, harness_mode, platform):
    """D89 의 HOME 격리는 WSL 에서 잰 것이다 — Windows 의 grok(node → Rust)은 홈을 USERPROFILE 로 찾는다.
    agy 와 같은 치환을 한다(A-5). 인증은 GROK_HOME 이 정하므로 영향이 없다."""
    cap: dict = {}
    monkeypatch.setattr("sys.platform", platform)
    monkeypatch.setattr("shutil.which", lambda *_, **__: None)     # Windows 인 척하는 리눅스에서는 그것이 돌지 않는다 - 실행 파일과 판을 찾는 두 길이 함께 쓴다
    monkeypatch.setattr(grok_cli, "run_cli", _cap(cap, stdout=_GROK_JSON))
    for key in ("USERPROFILE", "HOMEDRIVE", "HOMEPATH"):
        monkeypatch.setenv(key, "ORIGINAL_" + key)
    asyncio.run(GrokCLIAdapter(GROK_ENTRY).call("p", _n(harness_mode), ws))
    env = cap["env"]
    assert Path(env["HOME"]).is_dir()
    assert env["GROK_HOME"] != env["HOME"]                      # 인증은 여전히 GROK_HOME 쪽
    if platform == "win32":
        assert env["USERPROFILE"] == env["HOME"]
        assert (env["HOMEDRIVE"], env["HOMEPATH"]) == ntpath.splitdrive(env["HOME"])
    else:
        for key in ("USERPROFILE", "HOMEDRIVE", "HOMEPATH"):
            assert env[key] == "ORIGINAL_" + key


def test_grok_shell_home_is_not_the_grok_home(monkeypatch, ws, harness_mode):
    """둘은 **다른 dir** 이다. 같게 두면 GROK_HOME 에 복사한 auth·config 가 HOME 트리 안에
    놓여, 훗날 grok 이 HOME 을 훑는 경로가 하나라도 늘면 그대로 다시 새는 자리가 된다."""
    cap: dict = {}
    monkeypatch.setattr(grok_cli, "run_cli", _cap(cap, stdout=_GROK_JSON))
    asyncio.run(GrokCLIAdapter(GROK_ENTRY).call("p", _n(harness_mode), ws))
    home, gh = Path(cap["env"]["HOME"]), Path(cap["env"]["GROK_HOME"])
    assert home != gh, (home, gh)
    assert gh not in home.parents and home not in gh.parents, (home, gh)


def test_grok_disables_vendor_compat_layers(monkeypatch, ws, harness_mode):
    """2차 방어. HOME 격리가 1차이고 이건 그 위에 덧대는 것이다.

    ⚠️ 이름은 `grok inspect --json` 의 `externalCompat.cells` 로 잰 **열셋**이다(2026-09-28, grok 1.0.13 — claude·cursor 는
    여섯 면, codex 는 sessions 한 면). 2026-08-12 판에는 넷뿐이었다. 칸이 없는 이름을 늘려 적으면 조용히 무시돼서
    '막았다'는 착각만 생긴다 — 그래서 목록을 통째로 잠근다.
    """
    cap: dict = {}
    monkeypatch.setattr(grok_cli, "run_cli", _cap(cap, stdout=_GROK_JSON))
    asyncio.run(GrokCLIAdapter(GROK_ENTRY).call("p", _n(harness_mode), ws))
    env = cap["env"]
    surfaces = ("AGENTS", "HOOKS", "MCPS", "RULES", "SESSIONS", "SKILLS")
    measured = sorted([f"GROK_{v}_{s}_ENABLED" for v in ("CLAUDE", "CURSOR") for s in surfaces]
                      + ["GROK_CODEX_SESSIONS_ENABLED"])
    assert len(measured) == 13
    for k in measured:
        assert env.get(k) == "false", (k, env.get(k))
    ours = {*measured, *grok_settings.ISOLATED_ENV}                     # 뒤의 것은 계정에 붙은 원격 MCP 를 끄는 스위치다(D862)
    assert {k for k in env if k.startswith("GROK_") and k.endswith("_ENABLED")} == {k for k in ours if k.endswith("_ENABLED")}


# ── ⑥ 격리 홈에 복사하는 벤더 설정에서 개인 하네스를 걷는다(D117) ──────────
# 2026-09-25 이 기계의 실홈 모양(값은 가짜): kimi 는 개인 훅 7개·`[mcp.client]`·개인 스킬 폴더를,
# grok 은 개인 MCP 서버를 config.toml 에 들고 있었다. 격리 사본에는 그것이 없어야 한다.
_KIMI_REAL_CONFIG = """default_model = "kimi-code/k3"
extra_skill_dirs = [
  "C:/Users/me/.agents/skills",
  "C:/Users/me/more-skills",
]
merge_all_available_skills = true
workspace.requireTrust = false
telemetry = false

[loop_control]
max_retries_per_step = 3

[[hooks]]
event = "UserPromptSubmit"
command = "orca hook prompt"

[[hooks]]
event = "Stop"
command = "orca hook stop"

[mcp.client]
tool_call_timeout_ms = 60000

[providers."managed:kimi-code"]
type = "kimi"
base_url = "https://api.example/v1"

[providers."managed:kimi-code".oauth]
storage = "file"
key = "kimi-code"

[models."kimi-code/k3"]
provider = "managed:kimi-code"
model = "k3"
display_name = "K3 [preview]"
"""

_GROK_REAL_CONFIG = """[cli]
version = "1.0.13"

[[marketplace.sources]]
url = "https://example/market"

[mcp_servers.fusion]
url = "http://127.0.0.1:27182/mcp"
enabled = true

[ui]
theme = "dark"

[models]
default = "grok-4.7"
notes = \"\"\"
[hooks]
this is text inside a string, not a table
\"\"\"
"""


def _parsed(p: Path) -> dict:
    return tomllib.loads(p.read_text(encoding="utf-8"))


def test_kimi_isolated_config_drops_personal_hooks_mcp_and_skill_dirs(tmp_path):
    from backend.executor.adapters import isolation

    real = tmp_path / "real-kimi"
    real.mkdir()
    (real / "config.toml").write_text(_KIMI_REAL_CONFIG, encoding="utf-8")
    d = isolation.isolated_kimi_code_home(real=real)
    cfg = _parsed(d / "config.toml")
    for gone in ("hooks", "mcp", "extra_skill_dirs", "merge_all_available_skills", "workspace"):
        assert gone not in cfg, (gone, cfg)
    # 나머지(모델·프로바이더·루프 설정)는 원문 그대로 남는다 — 인증과 모델 선택이 살아야 한다
    assert cfg["default_model"] == "kimi-code/k3" and cfg["telemetry"] is False
    assert cfg["providers"]["managed:kimi-code"]["oauth"]["key"] == "kimi-code"
    assert cfg["models"]["kimi-code/k3"]["display_name"] == "K3 [preview]"
    assert cfg["loop_control"]["max_retries_per_step"] == 3
    # 실홈 원본은 건드리지 않는다
    assert (real / "config.toml").read_text(encoding="utf-8") == _KIMI_REAL_CONFIG


def test_an_isolated_kimi_trusts_no_project_whatever_the_persons_shell_says(tmp_path, monkeypatch):
    """사람이 물음을 꺼 둔 채로는 격리한 노드에서도 프로젝트의 서버가 시작됐다(2.11.0, 2026-12-29 실측)."""
    from backend.executor.adapters import isolation

    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setenv("KIMI_CODE_TRUST_WORKSPACE", "1")
    monkeypatch.setenv("KIMI_CODE_WATCH", "1")
    env = isolation.isolation_env("kimi", home=tmp_path / "kimi")
    assert (env["KIMI_CODE_TRUST_WORKSPACE"], env["KIMI_CODE_WATCH"]) == ("0", "0")


def test_grok_isolated_config_drops_personal_mcp_servers(tmp_path):
    """`_COMPAT_OFF` 는 claude·cursor 호환 층의 MCP 만 끈다 — grok 자기 설정의 `[mcp_servers]` 는 여기서 걷는다."""
    from backend.executor.adapters import isolation

    real = tmp_path / "real-grok"
    real.mkdir()
    (real / "config.toml").write_text(_GROK_REAL_CONFIG, encoding="utf-8")
    home = isolation.isolated_grok_home(real=real)
    cfg = _parsed(home / "config.toml")
    # 남길 표만 옮긴다(D862) - 화면 설정 · 플러그인 장터도 노드에 쓸 일이 없어 같이 빠진다
    assert set(cfg) == {"cli", "models"} and cfg["cli"]["version"] == "1.0.13"
    # 문자열 안의 `[hooks]` 줄은 표 머리가 아니다 — 값 그대로 산다
    assert "[hooks]" in cfg["models"]["notes"]


def test_stale_unsanitized_isolated_copy_is_rewritten_even_when_newer(tmp_path):
    """예전 코드가 `_copy_if` 로 통째 복사해 둔 사본은 원본보다 새것이라 mtime 으로는 영영 안 바뀐다
    (2026-09-25 이 기계의 `.cli-home/kimi-code-home/config.toml`). 정제는 mtime 을 보지 않는다."""
    import os as _os

    from backend.executor.adapters import isolation

    real = tmp_path / "real-kimi"
    real.mkdir()
    src = real / "config.toml"
    src.write_text(_KIMI_REAL_CONFIG, encoding="utf-8")
    dst = tmp_path / "iso" / "config.toml"
    dst.parent.mkdir()
    dst.write_text(_KIMI_REAL_CONFIG, encoding="utf-8")         # 훅을 든 옛 사본
    _os.utime(src, (1_000_000, 1_000_000))                          # 원본이 더 오래됐다
    assert isolation.copy_vendor_config(src, dst)
    assert "hooks" not in _parsed(dst)


@pytest.mark.parametrize("bad", [
    'default_model = "x"\n[[hooks]\nevent = "Stop"\n',            # 깨진 표 머리
    'hooks = [ { event = "Stop" }\n',                              # 닫히지 않은 값
    "title = 'unterminated\n",
])
def test_config_that_cannot_be_proven_clean_is_not_copied(tmp_path, bad):
    """정제를 증명 못 하면(원문이 TOML 로 안 읽히면) 사본을 두지 않는다 — 개인 훅이 도는 것보다 설정 없이 도는 쪽."""
    from backend.executor.adapters import isolation

    src, dst = tmp_path / "src.toml", tmp_path / "dst.toml"
    src.write_text(bad, encoding="utf-8")
    dst.write_text('[[hooks]]\nevent = "Stop"\n', encoding="utf-8")  # 남아 있던 옛 사본도 지운다
    assert isolation.copy_vendor_config(src, dst) is False
    assert not dst.exists()


def test_inline_root_hooks_and_dotted_mcp_keys_are_dropped():
    from backend.executor.adapters.isolation import sanitize_vendor_toml

    text = ('hooks = [ { event = "Stop", command = "x" },\n  { event = "Pre", command = "y" } ]\n'
            'mcp_servers.fusion.url = "http://127.0.0.1:1/mcp"\n'
            'default_model = "k"\n')
    clean = sanitize_vendor_toml(text)
    assert clean is not None
    assert tomllib.loads(clean) == {"default_model": "k"}


def test_kimi_call_home_carries_the_sanitized_config(monkeypatch, tmp_path, ws, harness_mode):
    """어댑터 경로 — 호출별 홈(KIMI_CODE_HOME)에 실리는 설정이 서브프로세스 시점에 정제본이어야 한다."""
    fake_home = tmp_path / "home"
    (fake_home / ".kimi-code").mkdir(parents=True)
    (fake_home / ".kimi-code" / "config.toml").write_text(_KIMI_REAL_CONFIG, encoding="utf-8")
    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))
    seen: dict = {}

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        seen["cfg"] = _parsed(Path(env["KIMI_CODE_HOME"]) / "config.toml")
        return ProcResult(0, _KIMI_STREAM, "", 0.1, False)

    monkeypatch.setattr(kimi_cli, "run_cli", _run)
    res = asyncio.run(KimiCLIAdapter(KIMI_ENTRY).call("p", _n(harness_mode), ws))
    assert res.ok
    assert "hooks" not in seen["cfg"] and "mcp" not in seen["cfg"]
    assert "extra_skill_dirs" not in seen["cfg"]
    assert seen["cfg"]["models"]["kimi-code/k3"]["model"] == "k3"


def test_grok_call_home_carries_the_sanitized_config(monkeypatch, tmp_path, ws, harness_mode):
    fake_home = tmp_path / "home"
    (fake_home / ".grok").mkdir(parents=True)
    (fake_home / ".grok" / "config.toml").write_text(_GROK_REAL_CONFIG, encoding="utf-8")
    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))
    seen: dict = {}

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        seen["cfg"] = _parsed(Path(env["GROK_HOME"]) / "config.toml")
        return ProcResult(0, _GROK_JSON, "", 0.1, False)

    monkeypatch.setattr(grok_cli, "run_cli", _run)
    asyncio.run(GrokCLIAdapter(GROK_ENTRY).call("p", _n(harness_mode), ws))
    assert "mcp_servers" not in seen["cfg"] and "ui" not in seen["cfg"]
    assert seen["cfg"]["models"]["default"] == "grok-4.7"
