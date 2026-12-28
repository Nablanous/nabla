"""하네스 프로브 — headless argv 를 짐작하지 않고 실측한다 (D106).

**실 CLI 를 안 부른다.** `run_cli` 를 갈아끼워 도움말과 응답을 흉내 낸다. 살아 있는
CLI 로는 수동 실측을 따로 했다(2026-08-26: `opencode` → `opencode run "<질문>"`,
11.8초, 답에 토큰 포함).

여기서 잠그는 것은 **무엇을 시도하지 않는가**다. 아무 플래그나 던지는 프로브는 남의 CLI 를
엉뚱하게 부르고, 그 실수의 대가는 우리가 못 예측한다.
"""
from __future__ import annotations
from _optional import needs_seed_roster

import asyncio
import json
import re

import pytest

from backend import harness_probe as hp
from backend.executor.adapters.cli_common import ProcResult

OPENCODE_HELP = """Commands:
  opencode run [message..]     run opencode with a message
  opencode serve               starts a headless opencode server
Options:
  -h, --help          show help
  -p, --password      basic auth password
      --prompt        prompt to use
"""

CODEX_HELP = """Usage: codex [OPTIONS]
  exec              Run Codex non-interactively [aliases: e]
Options:
  -h, --help
"""


# ── 후보 생성 ─────────────────────────────────────────────────────────
def test_a_subcommand_is_a_candidate_only_when_its_line_says_what_it_takes():
    assert ["run", "{prompt}"] in hp.candidates(OPENCODE_HELP)


def test_an_option_line_never_becomes_a_subcommand():
    """`--prompt   prompt to use` 에서 `prompt` 를 서브커맨드로 뽑던 버그(2026-08-26 실측)."""
    assert ["prompt", "{prompt}"] not in hp.candidates(OPENCODE_HELP)


def test_a_flag_the_help_never_mentions_is_never_tried():
    """도움말에 없는 플래그를 던지는 것이 곧 짐작이다."""
    cands = hp.candidates(CODEX_HELP)
    assert ["--print", "{prompt}"] not in cands
    assert ["--message", "{prompt}"] not in cands


def test_how_it_runs_counts_as_evidence_too():
    """`exec  Run Codex non-interactively` — 무엇을 받는지가 아니라 어떻게 도는지로 말한다."""
    assert ["exec", "{prompt}"] in hp.candidates(CODEX_HELP)


def test_the_bare_positional_is_always_last():
    """근거를 요구하지 않는 유일한 형태다 — 먼저 두면 엉뚱한 해석이 통과한다."""
    for help_text in (OPENCODE_HELP, CODEX_HELP, ""):
        assert hp.candidates(help_text)[-1] == ["{prompt}"]


def test_with_no_help_at_all_only_the_positional_remains():
    assert hp.candidates("") == [["{prompt}"]]


def test_cursor_family_has_a_read_only_trusted_probe_with_an_explicit_model():
    assert hp.family_of(r"C:\tools\cursor-agent.CMD") == "cursor"
    assert hp.family_of("cursor-agent") == "cursor"
    assert hp.FAMILIES["cursor"]["headless"] == [["--model", "auto", "--print", "--mode", "ask", "--trust", "{prompt}"]]
    assert "--mode" not in hp.FAMILIES["cursor"]["canonical"]


def test_opencodes_password_flag_is_not_mistaken_for_print():
    """`-p` 가 print 라는 보장이 없다 — opencode 에서는 password 다."""
    cands = hp.candidates(OPENCODE_HELP)
    assert cands.index(["run", "{prompt}"]) < cands.index(["-p", "{prompt}"])


# ── 실행 판정 ─────────────────────────────────────────────────────────
def _fake(monkeypatch, script):
    """argv → ProcResult. `script` 는 (매칭 토큰 → 결과) 이고 기본은 실패다."""
    seen = []

    async def fake(args, *, cwd, env, timeout=None, **_kw):
        seen.append(list(args))
        for token, result in script:
            if token is None or token in args:
                return result
        return ProcResult(1, "", "unrecognized", 0.1)

    monkeypatch.setattr(hp, "run_cli", fake)
    return seen


def _terminal_only(reg, command):
    """카탈로그에 실측 argv 가 없어 터미널(pty) 편으로 들어온 등록 — 자동 등록 · Add 가 만든 그대로(`roster._launch_only`)."""
    from backend import roster

    (reg / "harnesses.json").write_text(json.dumps({"harnesses": [
        {"id": command, "name": command, "detect": command, "launch": [command], "inject": "argv",
         "orca_hosted": False, "headless": None, "measured": False}]}), encoding="utf-8")
    roster.save_agent({"id": command, "name": command, "runtime": "cli", "surface": "pty",
                       "engine": {"command": command}, "capabilities": {}, "auth": {}, "source": "user"})


def test_exit_zero_is_not_enough_because_clis_print_help_and_exit_zero(reg_hermes, monkeypatch):
    """도움말을 뱉고 0 으로 끝나는 CLI 가 흔하다 — 답으로 세면 argv 가 거짓이 된다."""
    from backend import roster

    _fake(monkeypatch, [(None, ProcResult(0, OPENCODE_HELP, "", 0.1))])
    out = asyncio.run(hp.probe_agent_async("hermes"))
    assert out["ok"] is False and out["headless"] is None
    assert [a.get("why") for a in out["attempts"]] == ["printed its help instead of answering"]
    assert "(printed its help instead of answering)" in out["reason"]
    assert roster.get_agent("hermes")["last_probe"]["ok"] is False


def test_an_answer_without_the_token_keeps_a_quoted_address_as_it_came(reg_hermes, monkeypatch, caplog):
    """D703 · R09 - 시도 기록 `why` 에는 원시 출력·주소를 싣지 않고 닫힌 짧은 이유만 담으며, 진단은 서버 로그에만 남긴다."""
    bs = chr(92)
    email = f'"review-owner{bs}"workspace! test"@example.test'
    _fake(monkeypatch, [(None, ProcResult(0, f"Signed in as {email}", "", 0.1))])
    with caplog.at_level("WARNING", logger="nabla.harness_probe"):
        out = asyncio.run(hp.probe_agent_async("hermes"))
    why = out["attempts"][0]["why"]
    assert why == "answered without the token" and email not in why and bs * 2 not in why
    assert "answered without the token" in caplog.text


def test_a_cli_with_no_one_shot_mode_says_so_plainly(reg_hermes, monkeypatch):
    """도움말에 한 번 묻기의 근거가 없으면 남는 해석은 맨 위치 인자 하나다 — 그것이 답하지 않으면 터미널로 쓰라고 말한다."""
    _terminal_only(reg_hermes, "tui-only")
    seen = _fake(monkeypatch, [("--help", ProcResult(0, "Usage: tui-only", "", 0.1))])
    out = asyncio.run(hp.probe_agent_async("tui-only"))
    assert out["ok"] is False and out["family"] is None
    assert [argv for argv in seen if "--help" not in argv] == [["tui-only", hp.PROBE_TASK]]
    assert out["reason"] == "Probe failed (stopped with an error). Check agent settings and try again."


@needs_seed_roster
def test_cursor_probe_rejects_a_loader_that_cannot_preserve_real_multiline_prompts(reg_hermes, monkeypatch, caplog):
    """`.cmd` 로더가 여러 줄 질문을 지킬 수 없으면 `_winexec` 가 띄우기 전에 거절한다(`UnsafeShimError`) — Test 는 그것을 실패한 한 번으로 센다."""
    from backend import roster
    from _paths import REPO_ROOT

    doc = json.loads((REPO_ROOT / "registry" / "roster" / "cursor.json").read_text(encoding="utf-8"))
    doc.pop("provenance", None)  # 카탈로그 갱신 없이 등록 파일만 쓴다
    roster.save_agent(doc)

    async def run(args, **kwargs):
        assert "\n" in args[-1]
        raise hp._winexec.UnsafeShimError("unrecognized loader")

    monkeypatch.setattr(hp, "run_cli", run)
    with caplog.at_level("WARNING", logger="nabla.harness_probe"):
        out = asyncio.run(hp.probe_agent_async("cursor"))
    assert out["ok"] is False and out["headless"] is None
    assert len(out["attempts"]) == 1 and out["attempts"][0]["why"] == "could not start"
    assert "UnsafeShimError" in caplog.text and "unrecognized loader" in caplog.text
    assert "(could not start)" in out["reason"]


# ── agy stream-json — 실측 픽스처 (2026-09-07, agy 1.1.27, S7) ─────────────────────────────
# 원문에서 대표 줄만 남겼다(init 은 tools 목록을 잘랐다). 대화 id 는 익명 UUID 로 바꿨다.
AGY_STREAM_JSON = "\n".join([
    '{"event":"init","conversation_id":"00000000-0000-4000-8000-000000000000","init":{"cwd":"C:\\\\scratch","tools":["ask_permission","run_command"],"permission_mode":"request-review"}}',
    '{"event":"step_update","step_update":{"conversation_id":"00000000-0000-4000-8000-000000000000","step_index":0,"state":"DONE","step_type":"user_input"}}',
    '{"event":"step_update","step_update":{"conversation_id":"00000000-0000-4000-8000-000000000000","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"NABLA_PROBE_OK"}}',
    '{"event":"step_update","step_update":{"conversation_id":"00000000-0000-4000-8000-000000000000","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":1.9586592,"usage":{"input_tokens":6218,"output_tokens":67,"thinking_tokens":60,"cache_read_tokens":8126,"total_tokens":6285}}}',
    '{"event":"result","result":{"conversation_id":"00000000-0000-4000-8000-000000000000","status":"SUCCESS","response":"NABLA_PROBE_OK\\n","duration_seconds":2.1018934,"num_turns":1,"usage":{"input_tokens":6218,"output_tokens":67,"thinking_tokens":60,"cache_read_tokens":8126,"total_tokens":6285}}}',
])


def test_agy_stream_json_yields_the_final_text_from_a_measured_capture():
    """범용 갈래는 `type`·`text` 키를 찾는데 agy 는 `event`·`response`·`text_delta` 다 — 그래서
    2026-09-07 15:44 프로브가 성공인데 경고를 남겼다. 실측 모양으로 잠근다."""
    assert hp.final_text("agy-stream-json", AGY_STREAM_JSON) == hp.PROBE_TOKEN


def test_agy_stream_json_falls_back_to_the_deltas_when_no_result_event_arrived():
    truncated = "\n".join(AGY_STREAM_JSON.splitlines()[:4])
    assert hp.final_text("agy-stream-json", truncated) == hp.PROBE_TOKEN
    assert hp.final_text("agy-stream-json", "not json at all") == ""


# ── answer_source 측정 — 프로브 배선 (S9, D111) ─────────────────────────────────────────
@pytest.fixture
def reg_hermes(tmp_path, monkeypatch):
    """tmp 레지스트리 — hermes 한 편(token_path cwd 라 토큰 추출이 없다). 실 로스터·실홈을 안 건드린다."""
    import json
    from contextlib import contextmanager
    from pathlib import Path

    from backend import roster, storage

    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "models.json").write_text(json.dumps([
        {"id": "hermes", "interface": "cli", "adapter": "external", "command": "hermes",
         "cli": {"args": ["--profile", "personal", "-z", "{prompt}"], "output": "text"}},
    ]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))

    @contextmanager
    def _ws(label="probe"):
        d = tmp_path / f"ws-{label}"
        d.mkdir(exist_ok=True)
        yield d

    monkeypatch.setattr(hp.isolation, "scratch_workspace", _ws)
    monkeypatch.setattr(hp.harness_catalog, "installed_path", lambda c: f"/bin/{c}")
    roster.save_agent({"id": "hermes", "name": "Hermes", "runtime": "cli",
                       "engine": {"model_id": "hermes", "command": "hermes",
                                  "headless": {"args": ["--profile", "personal", "-z", "{prompt}"]}},
                       "capabilities": {}, "auth": {}, "source": "user"})
    return rd


def test_single_call_probe_preserves_prior_stream_resume_and_answer_store(reg_hermes, monkeypatch):
    """이번 호출에서 재지 않은 기존 실측을 지우거나 새 실측으로 주장하지 않는다."""
    from backend import answer_source, roster

    _fake(monkeypatch, [(None, ProcResult(0, f"{hp.PROBE_TOKEN} {hp.RESUME_TOKEN}", "", 0.5))])
    found = {"kind": "hermes-export", "token": "list", "list": ["hermes", "--profile", "personal", "sessions", "list"],
             "command": ["hermes", "--profile", "personal", "sessions", "export", "--session-id", "{session}",
                         "--format", "jsonl", "-", "--yes"], "measured_on": "2026-09-07T20:00:00+09:00"}

    def read(*args, **kw):
        pytest.fail("a single-call probe must not read a resume session's answer store")

    monkeypatch.setattr(answer_source, "read", read)
    doc = roster.get_agent("hermes")
    prior = {"stream": {"format": "hermes-text", "args": []},
             "resume": {"args": ["--in", "{cwd}", "--resume", "latest", "-z", "{prompt}"],
                        "token_path": "cwd"}, "answer_source": found}
    doc["engine"].update(prior)
    doc["capabilities"]["supports_session"] = True
    roster.save_agent(doc)
    out = asyncio.run(hp.probe_agent_async("hermes"))
    assert out["ok"] and out["resume"] is None and out["stream"] is None, out
    assert out["answer_source"] is None and len(out["attempts"]) == 1
    saved = roster.get_agent("hermes")
    assert {key: saved["engine"][key] for key in prior} == prior
    assert saved["capabilities"]["supports_session"] is True
    assert any("not checked" in w for w in saved["last_probe"]["warnings"])


@needs_seed_roster
def test_registered_cursor_can_be_saved_and_reprobed_read_only(reg_hermes, monkeypatch):
    """등록 파일의 의미 검증과 반복 프로브를 같이 지난다. headless 표지만 바꾸면 저장 단계에서 실패하던 회귀."""
    from backend import roster
    from _paths import REPO_ROOT

    shipped = REPO_ROOT / "registry" / "roster" / "cursor.json"
    doc = json.loads(shipped.read_text(encoding="utf-8"))
    doc.pop("provenance", None)  # 이 시험은 카탈로그 갱신 없이 등록 파일의 저장을 확인한다
    roster.save_agent(doc)
    calls = []

    async def fake(args, **kwargs):
        calls.append(args)
        return ProcResult(0, hp.PROBE_TOKEN, "", 0.1)

    monkeypatch.setattr(hp, "run_cli", fake)
    out = asyncio.run(hp.probe_agent_async("cursor"))
    assert out["ok"] and len(calls) == 1
    assert calls[0][calls[0].index("--mode") + 1] == "ask"
    saved = roster.get_agent("cursor")
    assert saved["surface"] == "headless" and saved["last_probe"]["ok"]
    assert saved["engine"]["args"] == saved["engine"]["headless"]["args"]
    assert "--mode" not in saved["engine"]["headless"]["args"]


@pytest.mark.parametrize("acp", [False, True])
def test_a_grok_limit_nabla_cannot_carry_over_stops_the_test_too(reg_hermes, monkeypatch, acp):
    """사람이 건 제한을 다 옮기지 못하면 제한 없이 부르지 않고 그렇게 말한다(D862). 화면이 읽는 `ProbeError` 여야 500 이 아니라 그 까닭이 보인다."""
    from backend import roster

    entry = ({"id": "grok", "interface": "cli", "adapter": "acp", "command": "grok", "acp": {"family": "grok", "command": ["grok", "agent", "stdio"]}} if acp else
             {"id": "grok", "interface": "cli", "adapter": "grok", "command": "grok"})
    (reg_hermes / "models.json").write_text(json.dumps([entry]), encoding="utf-8")
    roster.save_agent({"id": "grok", "name": "Grok", "runtime": "cli", "harness_mode": "isolated", "engine": {"model_id": "grok", "command": "grok"},
                       "capabilities": {}, "auth": {}, "source": "user"})
    calls = _fake(monkeypatch, [(None, ProcResult(0, hp.PROBE_TOKEN, "", 0.1))])
    said = "Grok Build was not started: config.toml could not be read."

    def refuse(*_args, **_kw):
        raise hp.isolation.grok_settings.Unreadable(said)
    monkeypatch.setattr(hp.isolation, "isolated_grok_runtime", refuse)
    monkeypatch.setattr(hp.isolation, "isolated_grok_shell_home", refuse)
    with pytest.raises(hp.ProbeError, match=re.escape(said)):
        asyncio.run(hp.probe_agent_async("grok"))
    assert not any(hp.PROBE_TOKEN in str(args) or "agent" in args for args in calls)


# ── 터미널 편으로만 들어오는 셋의 가족 — 그 CLI 의 `--help` 원문에서 읽은 꼴(D518, 2026-10-28) ──────────────────
@pytest.mark.parametrize("command, measured_with, canonical", [
    # "-p, --print  Print response and exit" — 권한 기본 `auto`(읽기 전용 도구만 자동 승인)를 프로브에서 명시한다
    ("devin", ["--permission-mode", "auto", "-p", "{prompt}"], ["-p", "{prompt}"]),
    # "exec [options] [prompt]  Run non-interactively" — 플래그 없는 exec 가 읽기 전용 단이다
    ("droid", ["exec", "{prompt}"], ["exec", "{prompt}"]),
    # "-p, --print  Print a response and exit" — 저장 세션은 프로브에서만 끈다
    ("prime-agent", ["--no-session", "-p", "{prompt}"], ["-p", "{prompt}"]),
])
def test_terminal_only_clis_get_their_documented_one_shot_form_in_one_call(reg_hermes, monkeypatch, command, measured_with, canonical):
    """Test(`probe_agent_async`)는 한 번만 부른다. 가족이 없으면 그 한 번이 도움말 짐작의 첫 후보다. 가족이 있으면 그 CLI 의 도움말이 적은
    꼴을 읽기 전용 단으로 부르고, 실행 선언에는 그 꼴의 뜻 부분만 굳힌다(이 시험의 가짜 CLI 는 폴더 신뢰를 묻지 않는다 — 진짜 Devin 은 아래)."""
    from backend import roster

    assert hp.family_of(rf"C:\tools\{command}.exe") == command and hp.family_of(f"{command}.ps1") == command
    # 터미널 편은 카탈로그의 `launch` 가 실행 선언이다(`roster._launch_only`) — 자동 등록 · Add 가 만든 그대로의 편을 심는다
    (reg_hermes / "harnesses.json").write_text(json.dumps({"harnesses": [
        {"id": command, "name": command, "detect": command, "launch": [command], "inject": "argv",
         "orca_hosted": False, "headless": None, "measured": False}]}), encoding="utf-8")
    roster.save_agent({"id": command, "name": command, "runtime": "cli", "surface": "pty",
                       "engine": {"command": command}, "capabilities": {}, "auth": {}, "source": "user"})
    calls = []

    async def fake(args, **kwargs):
        calls.append(list(args))
        return ProcResult(0, hp.PROBE_TOKEN, "", 0.1)

    monkeypatch.setattr(hp, "run_cli", fake)
    out = asyncio.run(hp.probe_agent_async(command))
    assert out["ok"] and out["family"] == command and len(calls) == 1, out
    assert calls[0] == [command] + [hp.PROBE_TASK if a == "{prompt}" else a for a in measured_with]
    saved = roster.get_agent(command)
    assert saved["engine"]["headless"]["args"] == canonical and saved["engine"]["headless"]["measured_with"] == measured_with
    assert saved["last_probe"]["ok"] and saved["surface"] == "pty"       # 표면은 덮지 않는다(`_record_success` 의 setdefault)


def test_opencode_2_is_tested_the_way_it_runs(reg_hermes, monkeypatch):
    """Test 의 한 번도 실행과 같은 말로 부른다 - 사람과 함께 쓰는 배경 서버를 띄우지 않는다. 굳히는 선언은 두 판이 함께 쓰는 1.x 의 말 그대로다."""
    from backend import harness_capabilities, opencode_cli, roster

    _terminal_only(reg_hermes, "opencode")
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    calls = _fake(monkeypatch, [(None, ProcResult(0, hp.PROBE_TOKEN, "", 0.1))])
    assert asyncio.run(hp.probe_agent_async("opencode"))["ok"]
    assert calls == [["opencode", "run", "--standalone", "--archived", hp.PROBE_TASK]]       # 이 에이전트는 격리로 돈다
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "1.19.6")
    first = _fake(monkeypatch, [(None, ProcResult(0, hp.PROBE_TOKEN, "", 0.1))])
    assert asyncio.run(hp.probe_agent_async("opencode"))["ok"] and first == [["opencode", "run", hp.PROBE_TASK]]
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    saved = roster.get_agent("opencode")
    assert saved["engine"]["headless"]["args"] == ["run", "{prompt}"]
    # 2.x 가 받지 못하는 설정은 부르지 않고 무엇을 고를지 말한다
    roster.save_agent({**saved, "engine": {**saved["engine"], "args": ["run", "--variant", "high", "{prompt}"]}})
    with pytest.raises(hp.ProbeError, match=re.escape(opencode_cli.NEEDS_MODEL)):
        asyncio.run(hp.probe_agent_async("opencode"))
    said = opencode_cli.BROKEN.format(name="opencode.jsonc")

    def refuse(*_args, **_kw):
        raise opencode_cli.BrokenSettings(said)
    monkeypatch.setattr(hp.isolation, "isolated_opencode_home", refuse)                       # 읽지 못한 설정도 500 이 아니라 그 까닭이 보인다
    with pytest.raises(hp.ProbeError, match=re.escape(said)):
        asyncio.run(hp.probe_agent_async("opencode"))
    assert len(calls) == 1


def test_devin_keeps_its_workspace_trust_check_on():
    """owner 결정(2026-10-29, D518) — Devin 의 작업 폴더 신뢰 검사를 끄지 않는다. 도움말이 끄는 길(`--respect-workspace-trust false`)을
    적지만 실행 선언에도 프로브 꼴에도 넣지 않는다. 그래서 Test 의 새 스크래치에서는 Devin 이 스스로 거절하고, 사람이 Devin 에서 신뢰한 폴더에서만 돈다."""
    fam = hp.FAMILIES["devin"]
    argvs = [fam["canonical"], *fam["headless"]]
    assert all("--respect-workspace-trust" not in argv for argv in argvs), argvs
    assert all("--dangerous" not in " ".join(argv) and "dangerous" not in argv for argv in argvs)   # 권한도 넓히지 않는다


# ── 프로브의 격리 env 는 어댑터와 같다(A-5, 2026-09-25) ────────────────────────────────
@pytest.mark.parametrize("kind", ["agy", "grok"])
@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_probe_env_isolates_the_windows_home_like_the_adapter(monkeypatch, tmp_path, kind, platform):
    """어댑터(agy·grok)는 Windows 에서 USERPROFILE·HOMEDRIVE·HOMEPATH 까지 격리 홈으로 맞춘다. 프로브가 HOME 만
    바꾸면 실홈으로 재고 격리 홈으로 도는 셈이다 — 모듈 머리말이 경고한 바로 그 어긋남."""
    import ntpath
    from pathlib import Path

    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    monkeypatch.setattr("sys.platform", platform)
    for key in ("USERPROFILE", "HOMEDRIVE", "HOMEPATH"):
        monkeypatch.setenv(key, "ORIGINAL_" + key)
    env = hp._family_env(kind)
    assert Path(env["HOME"]).is_dir()
    if platform == "win32":
        assert env["USERPROFILE"] == env["HOME"]
        assert (env["HOMEDRIVE"], env["HOMEPATH"]) == ntpath.splitdrive(env["HOME"])
    else:
        assert env["USERPROFILE"] == "ORIGINAL_USERPROFILE"


# ── 프로브 작업 폴더는 홈 밖 스크래치이고 끝나면 지운다(A-14, 2026-09-25) ──────────────────────
def test_the_probe_runs_outside_the_home_tree_and_cleans_up(tmp_path, monkeypatch):
    """예전엔 `tempfile.mkdtemp()` — Windows 의 %TEMP% 는 홈 안이라 D20 이 되살아났고, 폴더를 안 지워 실홈 TEMP 에
    `nabla-probe-*` 가 1,157개 쌓였다(pytest 한 번에 7개씩). 이제 `isolation.scratch_workspace` 를 쓴다. 가족이 없는 CLI 로 재서
    도움말(`_help_text`)과 한 번의 호출 둘 다의 작업 폴더를 본다 — 작업 폴더를 tmp 로 바꾸는 `reg_hermes` 는 쓰지 않는다."""
    from pathlib import Path

    from backend import hostpath, storage

    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "models.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(hp.harness_catalog, "installed_path", lambda c: f"/bin/{c}")
    _terminal_only(rd, "plain-cli")
    cwds: list[Path] = []

    async def fake(args, *, cwd, env, timeout=None, **_kw):
        cwds.append(Path(cwd))
        if "--help" in args:
            return ProcResult(0, OPENCODE_HELP, "", 0.1)
        return ProcResult(0, hp.PROBE_TOKEN if "run" in args else "", "", 0.1)

    monkeypatch.setattr(hp, "run_cli", fake)
    out = asyncio.run(hp.probe_agent_async("plain-cli"))
    assert out["ok"] is True and out["headless"]["args"] == ["run", "{prompt}"]
    root = Path(hostpath.scratch_root()).resolve()
    assert len(cwds) == 2 and all(root in c.resolve().parents for c in cwds), cwds
    assert all(not c.exists() for c in cwds)                    # 끝나면 지운다
    if hostpath.scratch_root_is_outside_home():
        assert all(Path.home().resolve() not in c.resolve().parents for c in cwds)


# ── 실측을 낸 CLI 의 판(D130) ───────────────────────────────────────────
@pytest.mark.parametrize("text,version", [
    ("2.1.283 (Claude Code)", "2.1.283"), ("kimi version 2.1.1", "2.1.1"), ("codex-cli 0.155.1", "0.155.1"),
    ("Hermes Agent v0.20.2 (2026.8.16) · upstream e46d4c0a", "0.20.2"), ("grok 1.0.13", "1.0.13"),
    ("dsh 0.1.1-rc.2", "0.1.1-rc.2"), ("\n\n1.18.31\nbuilt 2026-09-28", "1.18.31"),
    ("NABLA_PROBE_OK", None), ("built 2026-09-28", None), ("", None),
])
def test_the_version_is_read_from_the_first_line(text, version):
    assert hp.parse_version(text) == version


def test_a_version_command_that_fails_is_none_not_an_error(monkeypatch, tmp_path):
    def boom(command, env, cwd):
        raise OSError("no such command")

    monkeypatch.setattr(hp, "_version_text", boom)
    assert asyncio.run(hp.cli_version("x", {}, tmp_path)) is None
    monkeypatch.setattr(hp, "_version_text", lambda command, env, cwd: "x 3.4.5\n")
    assert asyncio.run(hp.cli_version("x", {}, tmp_path)) == "3.4.5"


def test_the_record_carries_the_version_only_when_it_was_read(monkeypatch):
    saved = []
    monkeypatch.setattr(hp.roster, "save_agent", lambda doc: saved.append(json.loads(json.dumps(doc))))
    out = {"command": "x", "headless": {"args": ["{prompt}"], "measured_on": "2026-09-28"},
           "stream": {"format": "text", "args": []}, "resume": None, "answer": "OK", "seconds": 1.0, "warnings": []}
    hp._record_success({"id": "x"}, {**out, "version": "3.4.5"})
    hp._record_success({"id": "x"}, {**out, "version": None})
    assert saved[0]["last_probe"]["version"] == "3.4.5" and "version" not in saved[1]["last_probe"]
