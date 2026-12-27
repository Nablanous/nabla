"""AGY의 긴 대화가 Windows 명령줄 한도에 걸리지 않고 원문 그대로 전달되는지 검증한다."""
import asyncio
import json
import subprocess

import pytest

from backend import _winexec
from backend.executor.adapters import antigravity_cli as agy
from backend.executor.adapters.cli_common import ProcResult, preamble_prompt


@pytest.fixture
def adapter(monkeypatch, tmp_path):
    monkeypatch.setattr(agy, "isolated_antigravity_home", lambda **kw: tmp_path)
    return agy.AntigravityCLIAdapter({"id": "antigravity", "command": "agy"})


@pytest.mark.parametrize("harness_mode", ["isolated", "inherit"])
@pytest.mark.parametrize("with_progress", [False, True])
@pytest.mark.parametrize("resume", [False, True])
def test_long_prompt_uses_stdin_with_lossless_context_and_resume(
        adapter, monkeypatch, tmp_path, harness_mode, with_progress, resume):
    monkeypatch.setattr(_winexec, "WINDOWS", True)
    prompt = 'Question "quoted"\n' + "긴 대화 \U0001f680\n" * 6000
    body = preamble_prompt(prompt, "System context", "Role context")
    spec = {"harness_mode": harness_mode, "model": {"submodel": "fixture-model"}, "effort": "high"}
    if resume:
        spec.update(memory="session", _engine={"resume": {"args": ["--conversation", "{session}", "-p", "{prompt}"]}})
    shown = []
    called = []

    async def run(args, **kw):
        called.append(args)
        assert _winexec.command_line_problem(args) is None
        assert "-p" not in args and "--print" not in args
        assert args[args.index("--input-format") + 1] == "stream-json"
        assert args[args.index("--output-format") + 1] == "stream-json"
        assert args[args.index("--mode") + 1] == "plan"
        assert args[args.index("--model") + 1] == "fixture-model"
        assert args[args.index("--effort") + 1] == "high"
        assert kw["timeout"] == 42
        lines = kw["input_text"].splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0]) == {"event": "user", "message": {"content": body}}
        if resume:
            assert args[args.index("--conversation") + 1] == "fixture-conversation"
        events = [
            {"event": "step_update", "step_update": {"step_index": 1, "state": "DONE",
                "step_type": "agent_response", "text_delta": "Answer",
                "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}}},
            {"event": "result", "result": {"status": "SUCCESS", "response": "Answer",
                "conversation_id": "fixture-conversation",
                "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}}},
        ]
        for event in events:
            kw["on_line"](json.dumps(event))
        return ProcResult(0, "\n".join(map(json.dumps, events)), "", .1)

    monkeypatch.setattr(agy, "run_cli", run)
    result = asyncio.run(adapter.call(prompt, spec, tmp_path, permission="plan", timeout=42,
        system_prompt="System context", context_md="Role context",
        resume_token="fixture-conversation" if resume else None,
        on_progress=shown.append if with_progress else None))
    assert len(called) == 1
    assert result.ok and result.text == "Answer"
    assert result.session_token == "fixture-conversation"
    assert result.tokens["total"] == (12 if resume else 120)
    assert shown == ([{"kind": "say", "text": "Answer"}] if with_progress else [])


@pytest.mark.parametrize("windows,prompt", [(True, "Short question"), (False, "long " * 9000)],
                         ids=["short-windows", "long-posix"])
def test_existing_argv_transport_is_preserved_when_it_fits(adapter, monkeypatch, tmp_path, windows, prompt):
    monkeypatch.setattr(_winexec, "WINDOWS", windows)
    called = []

    async def run(args, **kw):
        called.append(args)
        assert args[args.index("-p") + 1] == prompt
        assert "--input-format" not in args
        assert args[args.index("--output-format") + 1] == "json"
        assert kw["input_text"] is None
        return ProcResult(0, json.dumps({"status": "SUCCESS", "response": "Answer"}), "", .1)

    monkeypatch.setattr(agy, "run_cli", run)
    result = asyncio.run(adapter.call(prompt, {"harness_mode": "inherit"}, tmp_path, permission="plan"))
    assert result.ok and len(called) == 1


def test_limit_check_includes_the_resolved_executable_path(adapter, monkeypatch, tmp_path):
    monkeypatch.setattr(_winexec, "WINDOWS", True)
    executable = r"C:\Program Files\Fixture CLI\agy.exe"
    monkeypatch.setattr(agy.hostpath, "resolve_exe", lambda name: executable)
    calls = []

    async def run(args, **kw):
        calls.append((args, kw["input_text"]))
        return ProcResult(0, json.dumps({"status": "SUCCESS", "response": "Answer"}), "", .1)

    monkeypatch.setattr(agy, "run_cli", run)
    spec = {"harness_mode": "inherit"}
    asyncio.run(adapter.call("q", spec, tmp_path, permission="plan"))
    args = calls[0][0]
    overhead = len(subprocess.list2cmdline(args).encode("utf-16-le")) // 2 - 1
    prompt = "x" * (_winexec.CMDLINE_MAX - overhead)
    bare = [args[0], "-p", prompt, *args[3:]]
    assert _winexec.command_line_problem(bare) is None
    assert _winexec.command_line_problem([executable, *bare[1:]]) is not None
    result = asyncio.run(adapter.call(prompt, spec, tmp_path, permission="plan"))
    assert result.ok
    assert json.loads(calls[1][1])["message"]["content"] == prompt


def test_acp_launch_args_match_t3_code_flags_and_validate_app_data_dir(tmp_path):
    from pathlib import Path

    assert agy.acp_launch_args() == ["acp"]
    profile = tmp_path / "gemini-home"
    ws = tmp_path / "workspace"
    assert agy.acp_launch_args(
        gemini_dir=profile,
        add_dirs=[ws],
        process_per_session=True,
        sandbox=True,
        dangerously_skip_permissions=True,
    ) == [
        "acp",
        "--gemini-dir", str(profile.resolve()),
        "--app-data-dir", agy.ACP_APP_DATA_DIR,
        "--add-dir", str(ws.resolve()),
        "--process-per-session",
        "--sandbox",
        "--dangerously-skip-permissions",
    ]
    assert agy.acp_launch_args(app_data_dir="custom/sub") == ["acp", "--app-data-dir", "custom/sub"]
    assert agy.acp_launch_args(app_data_dir="custom\\sub") == ["acp", "--app-data-dir", "custom/sub"]
    for bad in (
        "",
        "   ",
        "/abs/path",
        "\\\\server\\share",
        "C:\\abs",
        "../escape",
        "a/../b",
        ".",
        "..",
        "{model}",
        "{emptydir}",
        "--sandbox",
        "a/--sandbox",
        "foo\x00bar",
        "foo\nbar",
        "foo\x7fbar",
        "foo:bar",
        "a/foo:bar",
        "~/evil",
        "a/ .. /b",
        "foo.",
        "foo ",
        "a//b",
        "a/",
    ):
        with pytest.raises(ValueError):
            agy.acp_launch_args(app_data_dir=bad)

    # Explicit empty/whitespace app_data_dir must still raise ValueError even when gemini_dir is set.
    for bad_app_data in ("", "   "):
        with pytest.raises(ValueError):
            agy.acp_launch_args(gemini_dir=profile, app_data_dir=bad_app_data)

    # Empty/whitespace gemini_dir and add_dirs entries are rejected.
    for bad_dir in ("", "   ", "\t\n", Path("   ")):
        with pytest.raises(ValueError):
            agy.acp_launch_args(gemini_dir=bad_dir)
        with pytest.raises(ValueError):
            agy.acp_launch_args(add_dirs=[bad_dir])
        with pytest.raises(ValueError):
            agy.acp_launch_args(add_dirs=[ws, bad_dir])

    # Bare str/bytes/os.PathLike for add_dirs must raise TypeError instead of iterating characters.
    class _DummyPathLike:
        def __fspath__(self) -> str:
            return str(ws)

    for bare_add_dirs in (str(ws), "", b"/tmp/ws", b"", ws, _DummyPathLike()):
        with pytest.raises(TypeError):
            agy.acp_launch_args(add_dirs=bare_add_dirs)


def test_acp_launch_args_rejects_template_placeholder_braces_in_dir_args(tmp_path, monkeypatch):
    from pathlib import Path
    from backend.executor.adapters.acp_cli import _argv, _mentions

    ws = tmp_path / "workspace"
    ws.mkdir()

    for bad_segment in ("{model}", "{effort}", "{emptydir}", "dir-{model}-end", "open{brace", "close}brace"):
        bad_path = tmp_path / bad_segment
        for candidate in (str(bad_path), bad_path):
            with pytest.raises(ValueError, match="placeholder braces"):
                agy.acp_launch_args(gemini_dir=candidate)
            with pytest.raises(ValueError, match="placeholder braces"):
                agy.acp_launch_args(add_dirs=[candidate])
            with pytest.raises(ValueError, match="placeholder braces"):
                agy.acp_launch_args(add_dirs=[ws, candidate])
            with pytest.raises(ValueError, match="placeholder braces"):
                agy.acp_model_spec(gemini_dir=candidate)
            with pytest.raises(ValueError, match="placeholder braces"):
                agy.acp_model_spec(add_dirs=[candidate])

    # Even a relative dir argument resolved against a cwd containing `{model}` must be rejected.
    brace_cwd = tmp_path / "parent-{model}"
    brace_cwd.mkdir()
    monkeypatch.chdir(brace_cwd)
    with pytest.raises(ValueError, match="placeholder braces"):
        agy.acp_launch_args(gemini_dir="sub")
    with pytest.raises(ValueError, match="placeholder braces"):
        agy.acp_launch_args(add_dirs=["sub"])

    # Clean paths leave `_mentions` False and survive `_argv` unchanged with None placeholders.
    monkeypatch.chdir(tmp_path)
    profile = tmp_path / "clean-profile"
    spec = agy.acp_model_spec(gemini_dir=profile, add_dirs=[ws])
    for placeholder in ("model", "effort", "emptydir"):
        assert _mentions(spec["acp"]["args"], placeholder) is False
    assert _argv(spec["acp"]["args"], {"model": None, "effort": None, "emptydir": None}) == spec["acp"]["args"]


def test_acp_model_spec_wires_acp_adapter_mcp_and_agy_env(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    from backend import roster, storage
    from backend.executor.adapters import adapter_capabilities, adapter_target, isolation
    from backend.executor.adapters.acp_cli import AcpCLIAdapter, acp_env
    from backend.executor.adapters.cli_common import AGY_SELF_UPDATE_ENV

    real_home = tmp_path / "real-home"
    fake_legacy = real_home / ".gemini" / "antigravity-cli"
    fake_legacy.mkdir(parents=True)
    (fake_legacy / "antigravity-oauth-token").write_text("fixture-marker", encoding="utf-8")
    cli_home = tmp_path / "cli-home"
    parent_gemini = tmp_path / "parent-gemini-home"
    parent_gemini.mkdir()

    def _forbid_print_isolation(*args, **kwargs):
        raise AssertionError("ACP isolation must never call print-mode isolated_antigravity_home()")

    monkeypatch.setattr(isolation, "isolated_antigravity_home", _forbid_print_isolation)
    monkeypatch.setattr(agy, "isolated_antigravity_home", _forbid_print_isolation)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: real_home))
    monkeypatch.setenv("NABLA_CLI_HOME", str(cli_home))
    monkeypatch.setenv("HOME", str(real_home))
    monkeypatch.setenv("GEMINI_HOME", str(parent_gemini))
    ambient_vars = {
        "GOOGLE_APPLICATION_CREDENTIALS": str(tmp_path / "parent-sa.json"),
        "GOOGLE_CLOUD_PROJECT": "parent-project",
        "GOOGLE_CLOUD_LOCATION": "us-central1",
        "GOOGLE_CLOUD_QUOTA_PROJECT": "parent-quota",
        "GOOGLE_GENAI_USE_VERTEXAI": "1",
        "GCLOUD_PROJECT": "parent-gcloud",
        "CLOUDSDK_CORE_PROJECT": "parent-sdk",
        "AGY_ACP_CCPA_PROJECT": "parent-ccpa",
        "AGY_ACP_ENABLE_OAUTH": "1",
        "AGY_ACP_FORCE_FILE_STORAGE": "0",
        "ANTIGRAVITY_HARNESS_PATH": str(tmp_path / "parent-harness"),
        "CHROME_CRASHPAD_PIPE_NAME": "fixture-crashpad-pipe",
    }
    for key, value in ambient_vars.items():
        monkeypatch.setenv(key, value)

    profile = tmp_path / "profile-gemini"
    spec = agy.acp_model_spec(gemini_dir=profile, process_per_session=True, extra_env={"AGY_ACP_FORCE_FILE_STORAGE": "1"})
    assert spec["acp"]["family"] == agy.ACP_FAMILY == "agy-acp"
    assert storage.validate_model_entry(spec) == []
    assert roster.validate_agent(roster.from_model_entry(spec)) == []
    assert adapter_target(spec).endswith("acp_cli:AcpCLIAdapter")
    assert adapter_capabilities(spec) == {"prompt_channel": "stdin", "consumes_mcp": True, "enforces_permission": "partial"}
    assert AcpCLIAdapter.isolates_for(spec) is True
    assert "--process-per-session" in spec["acp"]["args"]

    # (a) Explicit gemini_dir: isolated_antigravity_home is NEVER called, ambient env is stripped,
    #     GEMINI_HOME points only to the managed profile, and HOME is an empty isolated home.
    isolated_env = acp_env(spec, isolated=True)
    assert isolated_env is not None
    assert isolated_env[AGY_SELF_UPDATE_ENV] == "true"
    assert isolated_env["AGY_ACP_FORCE_FILE_STORAGE"] == "1"
    assert isolated_env["GEMINI_HOME"] == str(profile.resolve())
    assert Path(isolated_env["GEMINI_HOME"]).resolve() != parent_gemini.resolve()
    assert Path(isolated_env["HOME"]).resolve() == (cli_home / "agy-acp-empty-home").resolve()
    assert list(Path(isolated_env["HOME"]).rglob("*")) == []
    assert not (cli_home / "agy-acp-home").exists()
    if sys.platform == "win32":
        assert isolated_env["USERPROFILE"] == isolated_env["HOME"]
        assert isolated_env["HOMEDRIVE"] + isolated_env["HOMEPATH"] == isolated_env["HOME"]
    for key in ambient_vars:
        if key != "AGY_ACP_FORCE_FILE_STORAGE":
            assert key not in isolated_env, f"ambient env leaked into isolated ACP env: {key}"

    # When extra_env does not set AGY_ACP_FORCE_FILE_STORAGE, the inherited value is stripped too.
    plain_profile_spec = agy.acp_model_spec(gemini_dir=profile)
    plain_isolated = acp_env(plain_profile_spec, isolated=True)
    assert plain_isolated is not None
    assert "AGY_ACP_FORCE_FILE_STORAGE" not in plain_isolated
    assert plain_isolated["GEMINI_HOME"] == str(profile.resolve())

    # Inherit mode preserves real HOME while honoring explicit managed profile and self-update hygiene.
    inherit_env = acp_env(spec, isolated=False)
    assert inherit_env is not None
    assert inherit_env[AGY_SELF_UPDATE_ENV] == "true"
    assert inherit_env["AGY_ACP_FORCE_FILE_STORAGE"] == "1"
    assert inherit_env["GEMINI_HOME"] == str(profile.resolve())
    assert inherit_env["HOME"] == str(real_home)

    # Conflicting extra_env['GEMINI_HOME'] with gemini_dir is rejected; matching value succeeds cleanly.
    with pytest.raises(ValueError, match="conflicts with gemini_dir"):
        agy.acp_model_spec(gemini_dir=profile, extra_env={"GEMINI_HOME": str(tmp_path / "other-profile")})
    matching_spec = agy.acp_model_spec(gemini_dir=profile, extra_env={"gemini_home": str(profile)})
    assert matching_spec["acp"]["env"]["GEMINI_HOME"] == str(profile.resolve())
    assert "gemini_home" not in matching_spec["acp"]["env"]

    # (b) Raw agy-acp spec with --gemini-dir in args and no GEMINI_HOME in acp.env strips parent GEMINI_HOME completely.
    raw_spec = {
        "id": "antigravity-acp-raw",
        "interface": "cli",
        "adapter": "acp",
        "command": "agy",
        "cli_model": "agent-default",
        "submodels": ["agent-default"],
        "acp": {"args": ["acp", "--gemini-dir", str(profile.resolve())], "family": agy.ACP_FAMILY},
    }
    raw_isolated = acp_env(raw_spec, isolated=True)
    assert raw_isolated is not None
    assert "GEMINI_HOME" not in raw_isolated
    assert Path(raw_isolated["HOME"]).resolve() == (cli_home / "agy-acp-empty-home").resolve()
    for key in ambient_vars:
        assert key not in raw_isolated


def test_acp_model_spec_without_gemini_dir_isolates_without_leaking_parent_gemini_home(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    from backend import roster, storage
    from backend.executor.adapters import isolation
    from backend.executor.adapters.acp_cli import AcpCLIAdapter, acp_env
    from backend.executor.adapters.cli_common import AGY_SELF_UPDATE_ENV

    real_home = tmp_path / "real-home"
    fake_legacy = real_home / ".gemini" / "antigravity-cli"
    fake_legacy.mkdir(parents=True)
    (fake_legacy / "antigravity-oauth-token").write_text("fixture-marker", encoding="utf-8")
    cli_home = tmp_path / "cli-home"
    parent_gemini = tmp_path / "parent-gemini-home"
    parent_gemini.mkdir()

    def _forbid_print_isolation(*args, **kwargs):
        raise AssertionError("ACP isolation must never call print-mode isolated_antigravity_home()")

    monkeypatch.setattr(isolation, "isolated_antigravity_home", _forbid_print_isolation)
    monkeypatch.setattr(agy, "isolated_antigravity_home", _forbid_print_isolation)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: real_home))
    monkeypatch.setenv("NABLA_CLI_HOME", str(cli_home))
    monkeypatch.setenv("HOME", str(real_home))
    monkeypatch.setenv("GEMINI_HOME", str(parent_gemini))
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "parent-project")
    monkeypatch.setenv("AGY_ACP_ENABLE_OAUTH", "1")

    spec = agy.acp_model_spec()
    assert spec["acp"]["args"] == ["acp"]
    assert spec["acp"]["family"] == agy.ACP_FAMILY
    assert "GEMINI_HOME" not in spec["acp"]["env"]
    assert storage.validate_model_entry(spec) == []
    assert roster.validate_agent(roster.from_model_entry(spec)) == []
    assert AcpCLIAdapter.isolates_for(spec) is True

    # build_isolated=False (agent_billing probe) returns None without creating directories.
    assert acp_env(spec, isolated=True, build_isolated=False) is None
    assert not (cli_home / "agy-acp-home").exists()
    assert not (cli_home / "agy-acp-empty-home").exists()

    # Isolated mode strips parent GEMINI_HOME + ambient vars and pins GEMINI_HOME to an empty managed profile.
    isolated_env = acp_env(spec, isolated=True)
    assert isolated_env is not None
    assert isolated_env[AGY_SELF_UPDATE_ENV] == "true"
    assert Path(isolated_env["GEMINI_HOME"]).resolve() == (cli_home / "agy-acp-home").resolve()
    assert Path(isolated_env["GEMINI_HOME"]).resolve() != parent_gemini.resolve()
    assert Path(isolated_env["HOME"]).resolve() == (cli_home / "agy-acp-empty-home").resolve()
    assert list(Path(isolated_env["GEMINI_HOME"]).rglob("*")) == []
    assert list(Path(isolated_env["HOME"]).rglob("*")) == []
    assert "GOOGLE_CLOUD_PROJECT" not in isolated_env
    assert "AGY_ACP_ENABLE_OAUTH" not in isolated_env
    if sys.platform == "win32":
        assert isolated_env["USERPROFILE"] == isolated_env["HOME"]
        assert isolated_env["HOMEDRIVE"] + isolated_env["HOMEPATH"] == isolated_env["HOME"]

    # Inherit mode preserves the user's HOME and parent GEMINI_HOME.
    inherit_env = acp_env(spec, isolated=False)
    assert inherit_env is not None
    assert inherit_env["HOME"] == str(real_home)
    assert inherit_env["GEMINI_HOME"] == str(parent_gemini)
    assert inherit_env[AGY_SELF_UPDATE_ENV] == "true"

    with pytest.raises(ValueError, match="must not be empty"):
        agy.acp_model_spec(extra_env={"GEMINI_HOME": "   "})
