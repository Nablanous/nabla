"""범용 외부 CLI 어댑터(D62) — 선언만으로 외부 에이전트를 모델로 붙인다.

실 CLI 를 부르지 않는다(run_cli 를 가짜로 바꿔 argv 를 검사). 살아 있는 hermes 로는
수동 실측을 했고(`hermes --profile personal -z ...` → "서울", 5.5s), 여기서는 **선언이
argv 로 정확히 번역되는가**와 **파싱 계약**을 잠근다.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

import pytest

from backend.executor.adapters import adapter_target, build_adapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.external_cli import (
    ExternalCLIAdapter, preview_command, stream_progress)

HERMES = {
    "id": "hermes", "interface": "cli", "adapter": "external", "command": "hermes",
    "supports_session": False,
    "cli": {"args": ["--profile", "personal", "-z", "{prompt}"],
            "model_args": ["-m", "{model}"], "output": "text"},
}
OPENCLAW = {
    "id": "openclaw", "interface": "cli", "adapter": "external", "command": "openclaw",
    "supports_session": True,
    "cli": {"args": ["agent", "--agent", "main", "--json", "--message", "{prompt}"],
            "model_args": ["--model", "{model}"],
            "effort_args": ["--thinking", "{effort}"],
            "session_args": ["--session-id", "{session}"],
            "output": "json", "text_path": "reply.text", "session_path": "sessionId",
            "usage_path": "usage"},
}


def _capture(monkeypatch, stdout="답", returncode=0):
    """run_cli 를 가로채 argv·stdin 을 기록하고 정해진 출력을 돌려준다."""
    seen = {}

    async def fake(args, *, cwd, env, input_text, timeout, **_kw):
        seen["args"] = list(args)
        seen["input"] = input_text
        seen["env"] = env
        seen["timeout"] = timeout
        return ProcResult(returncode=returncode, stdout=stdout, stderr="",
                          duration=0.1, timed_out=False)

    monkeypatch.setattr("backend.executor.adapters.external_cli.run_cli", fake)
    return seen


#: 있는 폴더 - 볼 수 없는 폴더의 프로젝트는 믿지 않은 것으로 보고 다르게 띄운다(D890)
HERE = Path(tempfile.gettempdir())


def _run(entry, node, **kw):
    return asyncio.run(build_adapter(entry).call("PROMPT", node, HERE, **kw))


def test_factory_selects_generic_adapter():
    assert isinstance(build_adapter(HERMES), ExternalCLIAdapter)
    # adapter 필드가 command 보다 우선 — 'hermes' 라는 command 용 어댑터는 없다
    assert adapter_target(HERMES) is not None
    assert adapter_target({"interface": "cli", "command": "hermes"}) is None


def test_args_are_substituted_and_prompt_is_one_argv(monkeypatch):
    seen = _capture(monkeypatch)
    node = {"id": "n", "model": {"id": "hermes"}, "role_prompt": "역할"}
    _run(HERMES, node)
    assert seen["args"][:4] == ["hermes", "--profile", "personal", "-z"]
    # 프롬프트는 **한 개의 argv 원소** — 쪼개지면 CLI 가 다음 인자로 먹는다
    assert "PROMPT" in seen["args"][4] and len(seen["args"]) == 5
    assert seen["input"] is None


def test_a_row_that_starts_a_harness_of_nablas_own_in_another_way_starts_nothing(monkeypatch):
    """그렇게 뜬 DeepSeek 에는 권한 · 격리 · 비용이 걸리지 않는다(D880). 같은 낱말이 에이전트의 이름이면 그대로 돈다."""
    seen = _capture(monkeypatch)
    row = {**HERMES, "command": "volta", "cli": {"args": ["run", "dsh", "-p", "{prompt}"], "output": "text"}}
    res = _run(row, {"id": "n"})
    assert (res.ok, res.error, seen) == (False, "Teams and routines run DeepSeek only as Nabla's own DeepSeek model. Choose that one for this agent.", {})
    assert _run({**OPENCLAW, "cli": {**OPENCLAW["cli"], "args": ["agent", "--agent", "dsh", "{prompt}"], "output": "text"}}, {"id": "n"}).ok and "dsh" in seen["args"]


def test_optional_groups_are_dropped_whole(monkeypatch):
    """값 없는 묶음은 통째로 빠진다 — '-m' 만 남으면 다음 인자를 모델명으로 먹는다."""
    seen = _capture(monkeypatch)
    _run(HERMES, {"id": "n", "model": {"id": "hermes"}, "role_prompt": "r"})
    assert "-m" not in seen["args"]

    seen2 = _capture(monkeypatch)
    _run(HERMES, {"id": "n", "model": {"id": "hermes", "submodel": "claude-opus-5"},
                  "role_prompt": "r"})
    assert seen2["args"][-2:] == ["-m", "claude-opus-5"]


def test_effort_and_session_groups(monkeypatch):
    seen = _capture(monkeypatch, stdout=json.dumps({"reply": {"text": "hi"}}))
    node = {"id": "n", "model": {"id": "openclaw"}, "role_prompt": "r", "effort": "high"}
    _run(OPENCLAW, node, resume_token="S1")
    assert ["--thinking", "high"] == seen["args"][-4:-2]
    assert ["--session-id", "S1"] == seen["args"][-2:]


def test_session_group_skipped_when_not_supported(monkeypatch):
    """supports_session=false 면 resume_token 이 와도 세션 인자를 안 붙인다."""
    entry = {**OPENCLAW, "supports_session": False}
    seen = _capture(monkeypatch, stdout=json.dumps({"reply": {"text": "hi"}}))
    _run(entry, {"id": "n", "model": {"id": "x"}, "role_prompt": "r"}, resume_token="S1")
    assert "--session-id" not in seen["args"]


def test_stdin_mode_moves_prompt_off_argv(monkeypatch):
    entry = {**HERMES, "cli": {**HERMES["cli"], "stdin": True,
                               "args": ["--profile", "personal", "-z", "-"]}}
    seen = _capture(monkeypatch)
    _run(entry, {"id": "n", "model": {"id": "hermes"}, "role_prompt": "r"})
    assert "PROMPT" not in " ".join(seen["args"])
    assert "PROMPT" in seen["input"]


def test_text_output_is_stdout(monkeypatch):
    _capture(monkeypatch, stdout="  서울  \n")
    r = _run(HERMES, {"id": "n", "model": {"id": "hermes"}, "role_prompt": "r"})
    assert r.ok and r.text == "서울"


def test_json_output_paths(monkeypatch):
    payload = {"reply": {"text": "안녕"}, "sessionId": "abc",
               "usage": {"input_tokens": 10, "output_tokens": 3, "total_tokens": 13}}
    _capture(monkeypatch, stdout=json.dumps(payload))
    r = _run(OPENCLAW, {"id": "n", "model": {"id": "openclaw"}, "role_prompt": "r"})
    assert r.ok and r.text == "안녕"
    assert r.session_token == "abc"
    assert r.tokens["total"] == 13


def test_failures_are_reported_not_swallowed(monkeypatch):
    _capture(monkeypatch, stdout="", returncode=1)
    r = _run(HERMES, {"id": "n", "model": {"id": "hermes"}, "role_prompt": "r"})
    assert not r.ok and r.error

    _capture(monkeypatch, stdout="not json")
    r2 = _run(OPENCLAW, {"id": "n", "model": {"id": "openclaw"}, "role_prompt": "r"})
    assert not r2.ok and "JSON" in (r2.error or "")


def test_env_declared_in_entry_is_applied_after_clean_env(monkeypatch):
    entry = {**HERMES, "cli": {**HERMES["cli"], "env": {"HERMES_HOME": "/x/y"}}}
    seen = _capture(monkeypatch)
    _run(entry, {"id": "n", "model": {"id": "hermes"}, "role_prompt": "r"})
    assert seen["env"]["HERMES_HOME"] == "/x/y"
    # .env 의 API 키는 상속되지 않는다(clean_env 규약)
    assert not any(k.endswith("_API_KEY") for k in seen["env"])


def test_preview_command_is_shell_quoted():
    prev = preview_command(HERMES)
    assert prev.startswith("hermes --profile personal -z ")
    assert "<prompt>" in prev


@pytest.mark.parametrize("bad", [
    {"id": "x", "interface": "cli", "adapter": "external"},                 # command 없음
    {"id": "x", "interface": "cli", "adapter": "external", "command": "c"},  # cli.args 없음
])
def test_missing_declaration_is_a_clean_error(bad):
    r = asyncio.run(build_adapter(bad).call("P", {"id": "n", "role_prompt": "r"}, HERE))
    assert not r.ok and "external_cli" in (r.error or "")


# ── 라이브 출력 (2026-08-26) ──────────────────────────────────────────
# 이 어댑터는 `on_progress` 를 받고도 안 쓰고 있었다. 그래서 dsh·external 노드는 끝날
# 때까지 화면이 깜깜했다 — 이 제품이 파는 것이 "여러 에이전트가 협업하는 것을 본다"인데.
def test_a_plain_line_becomes_a_say_event():
    # 한 이벤트가 한 줄이고, 줄 끝 개행은 어댑터가 싣는다(D451) — 표시 계층은 `say` 조각을 이어 붙이기만 한다.
    assert stream_progress("Reading src/main.py") == {"kind": "say", "text": "Reading src/main.py\n"}


def test_blank_lines_say_nothing():
    assert stream_progress("   ") is None
    assert stream_progress("") is None


def test_a_json_envelope_is_not_paraded_as_progress():
    """`output: "json"` 의 결과 봉투는 답이다 — 답은 _parse 가 낼 몫이라 여기서 안 낸다."""
    assert stream_progress('{"text": "the answer", "usage": {}}') is None


def test_prose_that_merely_starts_with_a_bracket_still_speaks():
    """대괄호로 시작한다고 전부 JSON 은 아니다 — 그렇게 자르면 진짜 진행 줄이 사라진다."""
    ev = stream_progress("[info] connecting to the gateway")
    assert ev == {"kind": "say", "text": "[info] connecting to the gateway\n"}


def test_long_lines_are_capped_like_the_vendor_adapters():
    ev = stream_progress("x" * 500)
    assert ev["text"] == "x" * 200 + "\n"


def test_both_streams_are_heard_because_external_agents_talk_on_stderr(monkeypatch):
    """벤더 어댑터와 갈리는 지점 — 한쪽만 들으면 깜깜한 상태가 그대로 남는다."""
    seen = {}

    async def fake(args, *, cwd, env, input_text, timeout, on_line=None,
                   on_stderr_line=None, **_kw):
        seen["on_line"] = on_line
        seen["on_stderr_line"] = on_stderr_line
        on_line and on_line("from stdout")
        on_stderr_line and on_stderr_line("from stderr")
        return ProcResult(0, "답", "", 0.1)

    monkeypatch.setattr("backend.executor.adapters.external_cli.run_cli", fake)
    got = []
    a = ExternalCLIAdapter(HERMES)
    asyncio.run(a.call("q", {"id": "n1"}, HERE, on_progress=got.append))

    assert seen["on_line"] is not None and seen["on_stderr_line"] is not None
    assert [e["text"] for e in got] == ["from stdout\n", "from stderr\n"]
    assert {e["node"] for e in got} == {"n1"}


def test_without_a_progress_callback_streaming_stays_off(monkeypatch):
    """기존 경로 불변 — 표시할 곳이 없으면 줄 단위 펌프를 켤 이유가 없다."""
    seen = {}

    async def fake(args, *, cwd, env, input_text, timeout, on_line=None,
                   on_stderr_line=None, **_kw):
        seen["on_line"] = on_line
        seen["on_stderr_line"] = on_stderr_line
        return ProcResult(0, "답", "", 0.1)

    monkeypatch.setattr("backend.executor.adapters.external_cli.run_cli", fake)
    a = ExternalCLIAdapter(HERMES)
    asyncio.run(a.call("q", {"id": "n1"}, HERE))
    assert seen["on_line"] is None and seen["on_stderr_line"] is None

def test_ansi_escapes_are_stripped_from_progress_but_not_from_the_answer():
    """2026-08-26 실측(opencode): stdout(=답)은 깨끗하고 ANSI 는 stderr(=곁말)에만 있었다.

    표시층에서만 벗기는 이유는 답까지 정규화하면 우리가 그 CLI 의 출력을 해석해 다시 쓰는
    것이 되고, 그 해석이 틀리면 **아래 노드가 먹는 값이 조용히 달라지기** 때문이다.
    """
    E = chr(27)
    assert stream_progress(E + "[0m> build · x-preview") == {
        "kind": "say", "text": "> build · x-preview\n"}


def test_a_line_that_is_only_ansi_produces_no_event():
    """벗기고 나면 빈 줄이다 — 빈 이벤트를 내면 화면에 빈 행이 쌓인다."""
    E = chr(27)
    assert stream_progress(E + "[0m") is None
    assert stream_progress(E + "[2K" + E + "[1G") is None
