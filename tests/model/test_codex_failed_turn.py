"""codex 가 턴을 실패로 닫으면 답이 아니다 (V2-A-2, D116).

2차 감사: `ok = bool(text)` 만 봐서, 한도 초과로 `error`·`turn.failed` 를 내고 종료 코드 1 로 끝난 턴의 **중간 서술**
(`agent_message` "I will start by reading the repository layout.")이 `ok` 답이 됐고 폴백도 돌지 않았다. 실 codex 는
안 띄운다 — `run_cli` 를 가짜로 바꾸고 격리 홈·HOME 을 tmp 로 돌린다.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.executor.adapters import codex_cli
from backend.executor.adapters.base import is_auth_error, is_quota_error
from backend.executor.adapters.cli_common import ProcResult

NARRATION = "I will start by reading the repository layout."


def _stream(*events: dict) -> str:
    return "\n".join(json.dumps(e) for e in [{"type": "thread.started", "thread_id": "thr_1"}, *events])


def _say(text: str) -> dict:
    return {"type": "item.completed", "item": {"type": "agent_message", "text": text}}


FAILED = _stream(_say(NARRATION),
                 {"type": "error", "message": "You've hit your usage limit. Try again later."},
                 {"type": "turn.failed", "error": {"message": "You've hit your usage limit."}})


@pytest.fixture(autouse=True)
def _hermetic_homes(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))


def _call(monkeypatch, tmp_path, stdout: str, *, rc: int, last_msg: str | None = NARRATION):
    async def fake(args, *, cwd, env, input_text=None, timeout=None, **_kw):
        if last_msg is not None and "-o" in args:
            Path(args[args.index("-o") + 1]).write_text(last_msg, encoding="utf-8")
        return ProcResult(rc, stdout, "", 0.1)

    monkeypatch.setattr(codex_cli, "run_cli", fake)
    ws, art = tmp_path / "ws", tmp_path / "art"
    ws.mkdir(exist_ok=True)
    art.mkdir(exist_ok=True)
    ad = codex_cli.CodexCLIAdapter({"id": "codex", "command": "codex", "cli_model": "gpt-x"})
    return asyncio.run(ad.call("verify this", {"id": "verifier", "model": {"id": "codex"}}, ws,
                               artifacts_dir=art, timeout=30))


@pytest.mark.parametrize("rc", [1, 0])
def test_a_failed_turn_is_a_failure_with_the_vendor_message(monkeypatch, tmp_path, rc):
    res = _call(monkeypatch, tmp_path, FAILED, rc=rc)
    assert not res.ok
    assert res.text == "", "실패한 턴의 중간 서술이 답으로 실렸다"
    assert res.error == "Codex usage limit reached. Try again later." and is_quota_error(res.error)
    assert res.raw_error == "You've hit your usage limit." and res.exit_code == rc
    assert NARRATION in res.raw                      # 사람이 볼 자리는 남는다


def test_a_nonzero_exit_without_failure_events_is_still_a_failure(monkeypatch, tmp_path):
    res = _call(monkeypatch, tmp_path, _stream(_say("done"), {"type": "turn.completed", "usage": {}}), rc=2,
                last_msg="done")
    assert not res.ok and res.text == "" and res.error == "Codex failed. Try again."
    assert res.exit_code == 2 and res.raw_error == "codex exited with code 2"


def test_an_auth_failure_event_is_classified_as_auth(monkeypatch, tmp_path):
    stream = _stream({"type": "error", "message": "401 Unauthorized: your access token could not be refreshed"},
                     {"type": "turn.failed", "error": {"message": "401 Unauthorized: your access token could not be refreshed"}})
    res = _call(monkeypatch, tmp_path, stream, rc=1, last_msg=None)
    assert not res.ok and is_auth_error(res.error) and not is_quota_error(res.error)


def test_a_transient_error_the_turn_recovered_from_is_not_a_failure(monkeypatch, tmp_path):
    """재연결 안내 같은 일시 오류 뒤에 `turn.completed` 가 오면 복구된 턴이다 — 이것까지 실패로 보면 멀쩡한 답을 버린다."""
    stream = _stream({"type": "error", "message": "Reconnecting... 1/5"}, _say("ANSWER"),
                     {"type": "turn.completed", "usage": {"input_tokens": 3, "output_tokens": 1}})
    res = _call(monkeypatch, tmp_path, stream, rc=0, last_msg="ANSWER")
    assert res.ok and res.text == "ANSWER" and res.error is None


def test_an_error_event_with_no_turn_end_is_a_failure(monkeypatch, tmp_path):
    res = _call(monkeypatch, tmp_path, _stream(_say(NARRATION), {"type": "error", "message": "stream disconnected"}),
                rc=0)
    assert not res.ok and res.error == "Connection failed. Try again."
    assert res.raw_error == "stream disconnected" and res.failure_class == "transport"


@pytest.mark.parametrize("events,expected", [
    ([{"type": "turn.completed"}], None),
    ([{"type": "error", "message": "boom"}], "boom"),
    ([{"type": "error", "message": "boom"}, {"type": "turn.completed"}], None),
    ([{"type": "error", "message": "boom"}, {"type": "turn.failed", "error": {}}], "boom"),
    ([{"type": "turn.failed", "error": {"message": "limit"}}], "limit"),
    ([{"type": "turn.failed"}], "codex: the turn failed"),
])
def test_turn_failure_reads_the_last_turn_end(events, expected):
    assert codex_cli.turn_failure(_stream(*events)) == expected
