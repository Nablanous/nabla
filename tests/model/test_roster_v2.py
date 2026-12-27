"""로스터 manifest v2 + 에이전트 프로브 (M1, D108).

**실 CLI 를 안 부른다.** `run_cli` 를 갈아끼워 가족별 출력을 흉내 낸다 — 살아 있는
CLI 로는 이 기계에서 따로 실측했다(2026-09-03, `registry/roster/*.json` 의 `last_probe`).

여기서 잠그는 것은 셋이다. ① 스키마가 v2 필드를 **모양 그대로** 받고 짐작한 모양은 거른다.
② 프로브가 한 번의 실제 호출에서 확인한 headless 응답만 manifest 에 굳힌다.
③ 격리·작업 폴더는 어댑터와 같은 손잡이를 지난다(불변식 7).
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend import harness_probe as hp
from backend import roster
from backend.executor.adapters.cli_common import ProcResult

SESSION = "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"


@pytest.fixture
def reg(tmp_path, monkeypatch):
    """tmp 레지스트리 — 실 로스터·models.json 을 건드리지 않는다."""
    from backend import storage

    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "souls").mkdir()
    (rd / "models.json").write_text(json.dumps([
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True,
         "supports_session": True, "auth_file": str(tmp_path / "claude-auth.json")},
        {"id": "codex", "interface": "cli", "command": "codex", "agentic": True},
        {"id": "hermes", "interface": "cli", "adapter": "external", "command": "hermes",
         "cli": {"args": ["--profile", "personal", "-z", "{prompt}"], "output": "text"}},
        {"id": "delp", "interface": "cli", "adapter": "external", "command": "dsh",
         "cli": {"args": ["--profile", "headless", "--patch", "x.yml", "{prompt}"],
                 "output": "text"}},
    ]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    # 격리 dir 은 실홈의 크레덴셜을 복사한다 — 테스트에서는 아무것도 없는 홈을 준다
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    # 프로브의 작업 폴더도 tmp 로 — 실 스크래치 뿌리를 안 쓴다
    from contextlib import contextmanager

    @contextmanager
    def _ws(label="probe"):
        d = tmp_path / f"ws-{label}"
        d.mkdir(exist_ok=True)
        yield d

    monkeypatch.setattr(hp.isolation, "scratch_workspace", _ws)
    monkeypatch.setattr(hp.harness_catalog, "installed_path", lambda c: f"/bin/{c}")
    return rd


def _agent(rd, aid, **over):
    doc = {"id": aid, "name": aid.title(), "runtime": "cli", "engine": {"model_id": aid},
           "capabilities": {}, "source": "user"}
    doc.update(over)
    roster.save_agent(doc)
    return doc


# ── ① 스키마 ──────────────────────────────────────────────────────────
def test_v2_fields_are_accepted_in_the_shape_the_probe_writes(reg):
    doc = _agent(reg, "codex", surface="headless", engine={
        "model_id": "codex",
        "headless": {"args": ["exec", "{prompt}"], "measured_with": ["exec", "--json", "{prompt}"],
                     "measured_on": "2026-09-03"},
        "stream": {"format": "codex-jsonl", "args": ["--json"]},
        "resume": {"args": ["exec", "resume", "{session}", "{prompt}"], "token_path": "thread_id"},
    }, last_probe={"at": "2026-09-03T10:00:00", "ok": True, "seconds": 3.2,
                   "answer": "NABLA_PROBE_OK", "warnings": []})
    assert roster.validate_agent(doc) == []
    # JSON Schema 도 같은 말을 해야 한다 — 두 검증이 갈리면 화면과 서버가 다른 것을 받는다
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(roster.schema_path().read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema)


@pytest.mark.parametrize("bad, needle", [
    ({"surface": "tmux"}, "surface"),
    ({"engine": {"model_id": "codex", "headless": {"args": ["exec"]}}}, "{prompt}"),
    ({"engine": {"model_id": "codex", "stream": {"format": "morse", "args": []}}}, "stream.format"),
    ({"engine": {"model_id": "codex", "resume": {"args": ["exec", "resume", "{prompt}"],
                                                 "token_path": "thread_id"}}}, "{session}"),
])
def test_a_guessed_shape_is_rejected(reg, bad, needle):
    doc = {"id": "codex", "name": "Codex", "runtime": "cli", "engine": {"model_id": "codex"},
           "source": "user"}
    doc.update(bad)
    errs = roster.validate_agent(doc)
    assert errs and any(needle in e for e in errs), errs


def test_cwd_and_last_are_sessions_without_a_token(reg):
    """hermes 는 토큰이 없다 — 같은 작업 폴더가 곧 세션이다. 그 모양은 합법이어야 한다."""
    doc = {"id": "hermes", "name": "Hermes", "runtime": "cli", "engine": {
        "model_id": "hermes",
        "resume": {"args": ["--in", "{cwd}", "--resume", "latest", "-z", "{prompt}"],
                   "token_path": "cwd"}}, "source": "user"}
    assert roster.validate_agent(doc) == []


# ── pty-only manifest (S5, D110) ──────────────────────────────────────
def _catalog(reg, rows):
    from backend import harness_catalog as hc

    (reg / hc.CATALOG_FILE).write_text(json.dumps({"harnesses": rows}), encoding="utf-8")


def test_a_pty_agent_may_skip_args_when_the_catalog_has_a_launch(reg):
    """실행 선언이 **표에** 있다 — 여기서 args 를 요구하면 짐작해서 채우게 된다(D106)."""
    _catalog(reg, [{"id": "ghostly", "name": "Ghostly", "detect": "ghostly",
                    "launch": ["ghostly"]}])
    doc = {"id": "ghostly", "name": "Ghostly", "runtime": "cli", "surface": "pty",
           "engine": {"command": "ghostly"}, "source": "user"}
    assert roster.validate_agent(doc) == []


def test_a_pty_agent_without_a_catalog_row_still_needs_args(reg):
    """면제의 근거는 **파일**이지 호출자의 주장이 아니다 — surface 한 줄로 못 지나간다."""
    _catalog(reg, [])
    doc = {"id": "ghostly", "name": "Ghostly", "runtime": "cli", "surface": "pty",
           "engine": {"command": "ghostly"}, "source": "user"}
    errs = roster.validate_agent(doc)
    assert errs and any("engine.args" in e for e in errs), errs


def test_a_row_with_no_launch_does_not_grant_the_exemption(reg):
    """행은 있는데 띄울 argv 가 없다 — Nabla 가 시작할 수 없으므로 면제도 없다."""
    _catalog(reg, [{"id": "dsh", "name": "DeepSeek Harness", "detect": "dsh", "launch": []}])
    doc = {"id": "dsh", "name": "DeepSeek Harness", "runtime": "cli", "surface": "pty",
           "engine": {"command": "dsh"}, "source": "user"}
    errs = roster.validate_agent(doc)
    assert errs and any("engine.args" in e for e in errs), errs


def test_the_exemption_follows_the_user_override_command(reg):
    """면제 판정도 `row_for` 를 지난다 — 조인이 한 곳인 것의 값은 여기서 나온다.

    사용자가 Orca 에서 명령 이름을 바꾼 행(`command_override`)으로 들인 pty 에이전트가
    `validate_agent` 에서 부당하게 args 를 요구받지 않아야 한다(iterate 2회차).
    """
    _catalog(reg, [{"id": "ghostly", "name": "Ghostly", "detect": "ghostly",
                    "command_override": "spooky", "launch": ["spooky"]}])
    doc = {"id": "spooky", "name": "Ghostly", "runtime": "cli", "surface": "pty",
           "engine": {"command": "spooky"}, "source": "user"}
    assert roster.validate_agent(doc) == []


def test_a_headless_agent_never_gets_the_exemption(reg):
    """`surface` 를 안 적었으면 headless 다 — 그때는 argv 가 있어야 한다."""
    _catalog(reg, [{"id": "ghostly", "name": "Ghostly", "detect": "ghostly",
                    "launch": ["ghostly"]}])
    doc = {"id": "ghostly", "name": "Ghostly", "runtime": "cli",
           "engine": {"command": "ghostly"}, "source": "user"}
    errs = roster.validate_agent(doc)
    assert errs and any("engine.args" in e for e in errs), errs


def test_the_shipped_manifests_still_validate():
    """출하 로스터(`registry/roster/*.json` 전부)가 v2 스키마로도 통과한다 — 옛 dsh 시드 셋은 D198 로 빠졌다."""
    from _paths import REPO_ROOT

    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(roster.schema_path().read_text(encoding="utf-8"))
    for p in sorted((REPO_ROOT / "registry" / "roster").glob("*.json")):
        jsonschema.validate(json.loads(p.read_text(encoding="utf-8")), schema)


# ── ② 프로브 ──────────────────────────────────────────────────────────
def _script(monkeypatch, handler):
    """argv → ProcResult. handler(argv, cwd) 가 결과를 낸다. 본 argv 를 전부 기록한다."""
    seen: list[list[str]] = []

    async def fake(args, *, cwd, env, timeout=None, **_kw):
        seen.append(list(args))
        return handler(list(args), Path(cwd), env)

    monkeypatch.setattr(hp, "run_cli", fake)
    return seen


def _ok(stdout: str, rc: int = 0, stderr: str = "") -> ProcResult:
    return ProcResult(rc, stdout, stderr, 0.5)


@pytest.mark.parametrize("command,model_id", [("claude", "claude-code"), ("codex", "codex"),
                                             ("hermes", "hermes"), ("custom", "custom")])
@pytest.mark.parametrize("success", [True, False])
def test_agent_probe_spends_at_most_one_call_even_on_failure(reg, monkeypatch, command, model_id, success):
    """성공·토큰 누락 모두 추가 후보·stream·resume 호출을 하지 않는다."""
    _agent(reg, command, engine={"model_id": model_id, "command": command,
                                "headless": {"args": ["-p", "{prompt}"]}})

    def handler(argv, cwd, env):
        if "--version" in argv:
            return _ok("1.2.3")
        return _ok(hp.PROBE_TOKEN if success else "No probe token")

    seen = _script(monkeypatch, handler)
    out = hp.probe_agent(command)
    assert out["ok"] is success, out
    calls = [argv for argv in seen if "--version" not in argv and "--help" not in argv and "-h" not in argv]
    assert len(calls) == 1, calls
    assert len(out["attempts"]) == 1
    assert out["stream"] is None and out["resume"] is None


@pytest.mark.parametrize("failure", ["token", "timeout", "spawn"])
def test_unknown_cli_does_not_try_a_second_help_candidate(reg, monkeypatch, failure):
    _catalog(reg, [{"id": "custom", "name": "Custom", "detect": "custom", "launch": ["custom"]}])
    _agent(reg, "custom", engine={"command": "custom"}, surface="pty")

    def handler(argv, cwd, env):
        if "--help" in argv:
            return _ok("Commands:\n  run   Run a prompt\nOptions:\n  --prompt   prompt to use")
        if failure == "spawn":
            raise OSError("cannot start")
        if failure == "timeout":
            return ProcResult(-1, "", "timeout", 0.5, timed_out=True)
        return _ok("No token")

    seen = _script(monkeypatch, handler)
    out = hp.probe_agent("custom")
    assert out["ok"] is False
    assert len([argv for argv in seen if "--help" not in argv]) == 1, seen
    assert len(out["attempts"]) == 1


def test_claude_headless_is_measured_once_with_isolation_and_plan(reg, monkeypatch):
    _agent(reg, "claude", engine={"model_id": "claude-code"})

    def handler(argv, cwd, env):
        prompt = argv[argv.index("-p") + 1] if "-p" in argv else ""
        assert env.get("CLAUDE_CONFIG_DIR") and env.get("HOME"), "격리 손잡이가 빠졌다"
        assert "--permission-mode" in argv and "plan" in argv, "프로브는 읽기 전용이어야 한다"
        if "--output-format" in argv:                      # stream-json
            lines = [{"type": "system", "subtype": "init", "session_id": SESSION},
                     {"type": "assistant", "message": {"content": [{"type": "text", "text": "…"}]}},
                     {"type": "result", "result": hp.PROBE_TOKEN, "session_id": SESSION}]
            return _ok("\n".join(json.dumps(x) for x in lines))
        if "--resume" in argv:
            assert argv[argv.index("--resume") + 1] == SESSION
            return _ok("PINEAPPLE" if "remember" in prompt.lower() else "?")
        return _ok(hp.PROBE_TOKEN)

    seen = _script(monkeypatch, handler)
    out = hp.probe_agent("claude")
    assert out["ok"] is True
    assert out["headless"]["args"] == ["-p", "{prompt}"]
    assert "--no-session-persistence" in out["headless"]["measured_with"]
    assert out["stream"] is None and out["resume"] is None
    assert [a["step"] for a in out["attempts"]] == ["headless"]
    saved = roster.get_agent("claude")
    assert saved["engine"]["headless"]["measured_on"]
    assert "supports_session" not in saved["capabilities"]
    assert saved["last_probe"]["ok"] is True
    assert all(a[0] == "claude" for a in seen)


def test_codex_reads_the_answer_from_the_outfile_without_extra_calls(reg, monkeypatch):
    _agent(reg, "codex", engine={"model_id": "codex"})

    def handler(argv, cwd, env):
        assert env.get("CODEX_HOME")
        assert argv[1] == "exec"
        if "-o" in argv:
            Path(argv[argv.index("-o") + 1]).write_text(hp.PROBE_TOKEN, encoding="utf-8")
        if "--json" in argv:
            lines = [{"type": "thread.started", "thread_id": SESSION},
                     {"type": "item.completed", "item": {"type": "agent_message",
                                                          "text": hp.PROBE_TOKEN}}]
            return _ok("\n".join(json.dumps(x) for x in lines))
        if "resume" in argv:
            assert SESSION in argv and "--skip-git-repo-check" in argv
            return _ok("The word was PINEAPPLE.")
        return _ok("")                                             # 답은 -o 파일에

    _script(monkeypatch, handler)
    out = hp.probe_agent("codex")
    assert out["ok"] and out["headless"]["args"] == ["exec", "{prompt}"]
    assert out["stream"] is None and out["resume"] is None
    assert len(out["attempts"]) == 1


def test_hermes_keeps_its_declared_profile_prefix(reg, monkeypatch):
    """선언된 `--profile personal` 을 한 번의 headless 호출에도 보존한다."""
    _agent(reg, "hermes", engine={"model_id": "hermes"})

    def handler(argv, cwd, env):
        assert argv[1:3] == ["--profile", "personal"], argv
        if "--resume" in argv:
            assert argv[argv.index("--in") + 1] == str(cwd)
            return _ok("PINEAPPLE")
        return _ok(hp.PROBE_TOKEN)

    _script(monkeypatch, handler)
    out = hp.probe_agent("hermes")
    assert out["ok"]
    assert out["headless"]["args"] == ["--profile", "personal", "-z", "{prompt}"]
    assert out["stream"] is None and out["resume"] is None
    assert len(out["attempts"]) == 1


def test_dsh_is_probed_only_with_its_declared_argv(reg, monkeypatch):
    _agent(reg, "delp", runtime="dsh", engine={"model_id": "delp", "preset": "headless"})

    def handler(argv, cwd, env):
        assert argv[1:4] == ["--profile", "headless", "--patch"]
        return _ok(hp.PROBE_TOKEN)

    seen = _script(monkeypatch, handler)
    out = hp.probe_agent("delp")
    assert out["ok"] and out["resume"] is None and out["stream"] is None
    assert len([argv for argv in seen if "--version" not in argv]) == 1
    assert "supports_session" not in roster.get_agent("delp")["capabilities"]


def test_unchecked_stream_and_resume_are_reported_without_fabricating_capabilities(reg, monkeypatch):
    _agent(reg, "claude", engine={"model_id": "claude-code"})

    def handler(argv, cwd, env):
        if "--output-format" in argv:
            return _ok(hp.PROBE_TOKEN)             # JSON 이 아니라 그냥 텍스트
        if "--resume" in argv:
            return _ok("PINEAPPLE")
        return _ok(hp.PROBE_TOKEN)

    _script(monkeypatch, handler)
    out = hp.probe_agent("claude")
    assert out["ok"]
    assert out["stream"] is None
    assert any("not checked" in w for w in out["warnings"])
    assert out["resume"] is None
    assert "supports_session" not in roster.get_agent("claude")["capabilities"]


def test_a_failed_headless_probe_records_only_last_probe(reg, monkeypatch):
    _agent(reg, "codex", engine={"model_id": "codex"})
    _script(monkeypatch, lambda argv, cwd, env: _ok("", rc=1, stderr="Error: not logged in"))
    out = hp.probe_agent("codex")
    assert out["ok"] is False and "logged in" in out["reason"]
    saved = roster.get_agent("codex")
    assert saved["last_probe"]["ok"] is False
    assert "headless" not in saved["engine"]


def test_an_answer_without_the_token_never_counts(reg, monkeypatch):
    _agent(reg, "codex", engine={"model_id": "codex"})
    _script(monkeypatch, lambda argv, cwd, env: _ok("sure, anything you say"))
    assert hp.probe_agent("codex")["ok"] is False


@pytest.mark.parametrize("result, kind", [
    (_ok("Sure, here is something else"), "answered without the token"),
    (_ok("", rc=2, stderr="fatal: workspace C:\\Users\\someone\\proj is not allowed"), "stopped with an error"),
    (ProcResult(-1, "", "", 0.5, timed_out=True), "timed out"),
    (OSError("cannot start C:\\Users\\someone\\bin\\claude.exe"), "could not start"),
])
def test_a_failed_single_call_names_the_failure_without_echoing_cli_output(reg, monkeypatch, result, kind):
    """후보 하나만 돌렸으면 "어떤 argv 모양도 답하지 않았다" 고 말하지 않는다 — 실패의 갈래와 다음 행동만 말한다.
    CLI 의 원문은 그 줄에 싣지 않는다: 이 줄은 추적 파일 `registry/roster/<id>.json` 의 `last_probe.warnings` 로 남는다."""
    _agent(reg, "claude", engine={"model_id": "claude-code"})

    def handler(argv, cwd, env):
        if isinstance(result, Exception):
            raise result
        return result

    _script(monkeypatch, handler)
    out = hp.probe_agent("claude")
    assert out["ok"] is False
    assert out["reason"] == f"Probe failed ({kind}). Check agent settings and try again."
    assert "no argv shape" not in out["reason"] and "printed no help" not in out["reason"]
    persisted = roster.get_agent("claude")["last_probe"]["warnings"]
    assert persisted[0] == out["reason"]
    assert not any(raw in " ".join(persisted) for raw in ("Sure, here", "someone", "fatal:")), persisted


def test_an_http_agent_is_not_probed_with_argv(reg):
    _agent(reg, "api", runtime="openai_compat",
           engine={"base_url": "http://localhost:1", "model": "m"})
    with pytest.raises(hp.ProbeError):
        hp.probe_agent("api")


def test_an_anthropic_entry_becomes_an_anthropic_agent(reg):
    """S13 — api.format 이 런타임을 고른다: anthropic 은 Messages API. 검증은 openai_compat 과 같은 칸, 프로브는 거절."""
    entry = {"id": "claude-api-t", "interface": "api", "provider": "anthropic", "agentic": False,
             "api": {"format": "anthropic", "base_url": "https://api.anthropic.test/v1", "api_key_env": "X", "model": "claude-haiku-4-5"},
             "submodels": ["claude-haiku-4-5"]}
    doc = roster.from_model_entry(entry)
    assert doc["runtime"] == "anthropic" and doc["engine"]["model_id"] == "claude-api-t"
    assert doc["engine"]["model"] == "claude-haiku-4-5" and doc["engine"]["submodels"] == ["claude-haiku-4-5"]   # 배지·인스펙터 목록의 근거(설계 회차 1 #5)
    assert roster.validate_agent(doc) == []
    bad = dict(doc, engine={"model": "m"})
    assert any("runtime=anthropic needs" in e for e in roster.validate_agent(bad))
    _agent(reg, "anth", runtime="anthropic", engine={"base_url": "https://api.anthropic.test/v1", "model": "m"})
    with pytest.raises(hp.ProbeError):
        hp.probe_agent("anth")


# ── ③ 파서 ────────────────────────────────────────────────────────────
def test_stream_parsers_find_the_final_text_per_format():
    tok = hp.PROBE_TOKEN
    claude = "\n".join(json.dumps(x) for x in [
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "thinking"}]}},
        {"type": "result", "result": tok}])
    kimi = "\n".join(json.dumps(x) for x in [
        {"role": "assistant", "content": [{"type": "think", "text": "hm"}]},
        {"role": "assistant", "content": [{"type": "text", "text": tok}]}])
    grok = "\n".join(json.dumps(x) for x in [
        {"jsonrpc": "2.0", "method": "session/update",
         "params": {"sessionId": SESSION, "update": {"sessionUpdate": "agent_message_chunk",
                                                     "content": {"type": "text", "text": "NABLA_"}}}},
        {"jsonrpc": "2.0", "method": "session/update",
         "params": {"sessionId": SESSION, "update": {"sessionUpdate": "agent_message_chunk",
                                                     "content": {"type": "text", "text": "PROBE_OK"}}}}])
    assert hp.final_text("claude-stream-json", claude) == tok
    assert hp.final_text("kimi-stream-json", kimi) == tok
    assert hp.final_text("grok-acp-ndjson", grok) == tok
    assert hp.final_text("grok-json", json.dumps({"text": tok, "sessionId": SESSION})) == tok
    assert hp.final_text("text", "\x1b[1m" + tok + "\x1b[0m\n") == tok


def test_family_is_read_from_the_command_name_whatever_the_extension():
    assert hp.family_of("codex") == "codex"
    assert hp.family_of(r"C:\Users\x\AppData\Roaming\npm\grok.CMD") == "grok"
    assert hp.family_of("some-unknown-cli") == ""


# ── harness_mode (D111, S8) ─────────────────────────────────────────────
def test_harness_mode_is_accepted_and_a_guess_is_refused(reg):
    _agent(reg, "claude", harness_mode="inherit")
    assert roster.get_agent("claude")["harness_mode"] == "inherit"
    with pytest.raises(ValueError):
        _agent(reg, "codex", harness_mode="sandbox")


# ── transport (S9, D111) ─────────────────────────────────────────────────
def test_transport_is_accepted_and_a_guess_is_refused(reg):
    """manifest 최상위 `transport` 는 headless|pty 둘뿐 — 오타는 저장이 거절된다."""
    _agent(reg, "claude", transport="pty")
    assert roster.get_agent("claude")["transport"] == "pty"
    with pytest.raises(ValueError):
        _agent(reg, "codex", transport="tty")
