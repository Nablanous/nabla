"""claude `_parse` 의 실패 분류 (A-19).

2026-09-25 감사: 비-JSON 실패는 `error=None` 으로 실렸고(stderr 를 안 봤다), 실패 subtype 검사는 `== "error"` 라
실제 값(`error_max_turns`·`error_during_execution`)에 안 걸렸고, 비스트림에서 result 가 비면 stdout JSON 전문이
답이 되어 `ok` 로 넘어갔다. 실 CLI 0 — `_parse` 에 ProcResult 를 직접 넣는다.
"""
from __future__ import annotations

import json

import pytest

from backend.executor.adapters.base import is_auth_error
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult

AD = ClaudeCLIAdapter({"id": "claude-code", "command": "claude"})


def _parse(rc: int, stdout: str, stderr: str = "", *, streaming: bool = False):
    return AD._parse(ProcResult(rc, stdout, stderr, 0.1), None, streaming=streaming)


def test_a_plain_text_failure_carries_stderr_so_the_runner_can_classify_it():
    res = _parse(1, "", "Invalid API key · Please run /login")
    assert not res.ok and res.error == "Claude authentication failed. Sign in and try again."
    assert res.raw_error == "Invalid API key · Please run /login" and res.exit_code == 1
    assert is_auth_error(res.error) and res.failure_class == "auth"


def test_a_plain_text_failure_on_stdout_is_the_reason():
    res = _parse(1, "Credit balance is too low\n")
    assert not res.ok and res.error == "Claude usage limit reached. Try again later."
    assert res.raw_error == "Credit balance is too low" and res.failure_class == "usage_limit"


def test_a_silent_failure_names_the_exit_code():
    res = _parse(2, "")
    assert not res.ok and res.error == "Claude failed. Try again."
    assert res.exit_code == 2 and res.raw_error == "claude exited with code 2"


@pytest.mark.parametrize("subtype,expected", [
    ("error_max_turns", "Turn limit reached."),
    ("error_during_execution", "Claude failed. Try again."),
])
def test_real_error_subtypes_are_failures(subtype, expected):
    obj = {"type": "result", "subtype": subtype, "is_error": False, "num_turns": 30, "session_id": "s"}
    res = _parse(0, json.dumps(obj))
    assert not res.ok and res.error == expected
    assert res.raw_error == f"claude error ({subtype})"
    assert res.session_token == "s"


def test_an_empty_result_is_not_replaced_by_the_json_blob():
    obj = {"type": "result", "subtype": "success", "is_error": False, "result": "", "session_id": "s"}
    res = _parse(0, json.dumps(obj))
    assert not res.ok and res.text == "" and res.error == "No response returned. Try again."
    assert res.raw_error == "claude: empty response"


def test_a_stream_without_a_result_line_says_so_without_dumping_the_stream():
    ndjson = json.dumps({"type": "system", "subtype": "init", "tools": ["Read"]}) + "\n"
    died = _parse(0, ndjson, streaming=True)
    assert not died.ok and died.error == "No response returned. Try again."
    assert died.raw_error == "claude: the stream ended without a result"
    crashed = _parse(1, ndjson, streaming=True)
    assert not crashed.ok and crashed.error == "Claude failed. Try again."
    assert crashed.exit_code == 1 and crashed.raw_error == "claude exited with code 1"


def test_plain_text_success_is_unchanged():
    res = _parse(0, "PONG\n")
    assert res.ok and res.text == "PONG" and res.error is None


def test_a_normal_result_is_unchanged():
    obj = {"type": "result", "subtype": "success", "result": "답", "session_id": "s1",
           "usage": {"input_tokens": 1, "output_tokens": 1}}
    res = _parse(0, json.dumps(obj))
    assert res.ok and res.text == "답" and res.error is None and res.session_token == "s1"
