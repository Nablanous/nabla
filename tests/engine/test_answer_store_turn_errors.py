"""벤더가 턴을 오류로 닫으면 그 노드는 실패다 — 화면 스크랩으로 내려가지 않는다 (D116, 실모델 run 82b3d2feaf65).

kimi 는 403(`provider.auth_error`)을 `wire.jsonl` 의 `turn.ended reason=failed` 로 남겼다. 리더가 그것을 "텍스트 없는
완료" 로 읽고 None 을 내자 PtySession 이 스크랩으로 떨어졌고, 스크랩이 되비친 프롬프트 속 스키마 JSON 을 판정으로
넘겼다. 여기서 잠그는 것: 리더가 오류를 **오류로** 말하고, PtySession 이 그 문면으로 노드를 실패시킨다.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from backend import answer_source as asrc

CWD = Path(r"C:\Users\Public\nabla-exec\run1\004_verifier")


def _kimi_store(tmp_path: Path, rows: list[dict], cwd: Path = CWD) -> dict[str, str]:
    home = tmp_path / "kimi-home"
    sess = home / "sessions" / "wd_004_verifier_abcdef123456" / "session_c6dda92d-0000-4000-8000-000000000001"
    (sess / "agents" / "main").mkdir(parents=True)
    (sess / "agents" / "main" / "wire.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    (home / "session_index.jsonl").write_text(json.dumps({
        "sessionId": sess.name, "sessionDir": str(sess), "workDir": str(cwd)}) + "\n", encoding="utf-8")
    return {"KIMI_CODE_HOME": str(home)}


def _turn(t_ms: int, ended: dict, prompt: str = "verify") -> list[dict]:
    return [
        {"type": "metadata", "protocol_version": "1.5", "created_at": t_ms},
        {"type": "turn.prompt", "input": [{"type": "text", "text": prompt}], "time": t_ms},
        {"type": "context.append_loop_event", "event": {"type": "step.begin", "turnId": "0", "step": 1},
         "time": t_ms + 10},
        {"type": "turn.ended", "turnId": 0, **ended, "time": t_ms + 900},
    ]


_AUTH_ERROR = {"reason": "failed", "error": {
    "code": "provider.auth_error", "name": "APIStatusError",
    "message": "403 Your current subscription does not have access to Kimi Code right now."}}


def test_a_failed_kimi_turn_is_an_error_with_the_vendor_message(tmp_path):
    since = time.time()
    env = _kimi_store(tmp_path, _turn(int(since * 1000) + 100, _AUTH_ERROR))
    ans = asrc.read(asrc.spec_for(None, command="kimi"), env=env, home=tmp_path / "home", cwd=CWD, since=since)
    assert ans is not None and ans.state == asrc.ERROR and not ans.complete
    assert "provider.auth_error" in ans.error and "403" in ans.error
    assert ans.text == ""


def test_a_cancelled_kimi_turn_is_an_error_not_an_empty_answer(tmp_path):
    since = time.time()
    env = _kimi_store(tmp_path, _turn(int(since * 1000) + 100, {"reason": "cancelled"}))
    ans = asrc.read(asrc.spec_for(None, command="kimi"), env=env, home=tmp_path / "home", cwd=CWD, since=since)
    assert ans is not None and ans.state == asrc.ERROR and ans.error == "turn cancelled"


def test_a_completed_kimi_turn_still_reads_as_the_answer(tmp_path):
    since = time.time()
    t = int(since * 1000) + 100
    rows = _turn(t, {"reason": "completed"})
    rows.insert(3, {"type": "context.append_loop_event", "time": t + 20, "event": {
        "type": "content.part", "turnId": "0", "step": 1, "part": {"type": "text", "text": "OK"}}})
    env = _kimi_store(tmp_path, rows)
    ans = asrc.read(asrc.spec_for(None, command="kimi"), env=env, home=tmp_path / "home", cwd=CWD, since=since)
    assert ans is not None and ans.complete and ans.text == "OK"


class _Term:
    """되비친 프롬프트 안에 스키마 JSON 이 보이는 화면 — 스크랩으로 내려가면 이것을 판정으로 읽을 수 있다."""

    def __init__(self, screen: str):
        self.id = "t"
        self._screen = screen
        self.cols, self.rows = 120, 32
        self.alive = True
        self.exit_note = None
        self.turn = None
        self.turn_at = None

    def buffer(self):
        return self._screen

    def subscribe(self):
        return None

    def unsubscribe(self, q):
        return None


@pytest.fixture
def kimi_pty(monkeypatch):
    from backend.executor.sessions import PtySession
    from backend.terminal import idle
    from backend.terminal import session as term

    screen = '\x1b[1;1H{"verdict": "pass|fail", "failed_items": "list"}\r\n'
    monkeypatch.setattr(term, "open_session", lambda argv, **kw: _Term(screen))

    async def wait_idle(session, **kw):
        return "idle"

    monkeypatch.setattr(idle, "wait_idle", wait_idle)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 0.0)


def test_the_pty_node_fails_with_the_vendor_error_instead_of_scraping(tmp_path, kimi_pty, monkeypatch):
    from backend.executor.sessions import PtySession

    since = time.time()
    # 실 kimi 는 타이핑한 본문(끝의 턴 표지 포함)을 turn.prompt 에 남긴다 — 리더는 그 표지로 이 턴을 고른다(V2-E-5)
    monkeypatch.setattr(asrc, "new_turn_nonce", lambda: "0123456789ab")
    work = tmp_path / "004_verifier"
    work.mkdir()                                            # 볼 수 없는 폴더는 믿지 않은 것이라 Kimi 의 창을 열지 않는다(D890)
    env = _kimi_store(tmp_path, _turn(int(since * 1000) + 100, _AUTH_ERROR,
                                      prompt=asrc.with_turn_mark("verify", "0123456789ab")), work)
    row = {"id": "kimi", "detect": "kimi", "launch": ["kimi"], "inject": "argv"}
    sess = PtySession(row, env=env, api_base=None)
    res = asyncio.run(sess.send("verify", {"id": "verifier"}, work))
    assert not res.ok and res.text == ""
    assert res.error == "The agent authentication failed. Sign in and try again.", res.error
    assert (res.raw_error or "").startswith("kimi-wire: provider.auth_error"), res.raw_error
    assert res.failure_class == "auth" and not res.retryable
    assert res.answer_source == "kimi-wire" and res.confidence == "none"
