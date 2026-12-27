"""kimi 리더는 이 노드의 작업 폴더 세션만 읽고, 스크랩은 벤더 오류 화면을 답으로 받지 않는다 — 2026-09-25 실모델 run 4ad8626a2503.

같은 403 이 D116 수정 뒤에도 첫 호출에서 `ok` 로 기록됐다. kimi 가 `session_index.jsonl` 에 이 세션을 늦게 적는 동안 리더가
`wd_*` 전부의 최신 wire 로 떨어졌고(사용자가 Orca 에서 쓰던 다른 kimi 대화를 볼 수 있는 길), 45초 유예 뒤 스크랩이 오류 화면을
답으로 넘겼다. 구조화 계약이라 재요청에서야 드러났다 — 산문 노드였으면 오류 문면이 하류로 흘렀다.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from backend import answer_source as asrc
from backend.executor.sessions import _screen_vendor_error

# 작업 폴더는 그 OS 의 경로다 — 리눅스의 Path 는 역슬래시를 구분자로 보지 않아서 Windows 경로 문자열로는 폴더 이름을 못
# 뽑는다(리눅스에서만 두 테스트가 실패했다, 2026-09-25 WSL 재현). 실제 러너가 넘기는 cwd 는 언제나 그 OS 의 경로다.
_WIN = os.name == "nt"
CWD = Path(r"C:\Users\Public\nabla-exec\run2\004_verifier") if _WIN else Path("/tmp/nabla-exec/run2/004_verifier")
OTHER = Path(r"C:\Users\someone\orca\projects\my project") if _WIN else Path("/home/u/orca/projects/my project")


def _wire(home: Path, wd: str, sid: str, rows: list[dict], mtime: float) -> Path:
    p = home / "sessions" / wd / f"session_{sid}" / "agents" / "main" / "wire.jsonl"
    p.parent.mkdir(parents=True)
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    os.utime(p, (mtime, mtime))
    return p


def _turn(t_ms: int, ended: dict, text: str | None = None) -> list[dict]:
    rows = [{"type": "turn.prompt", "input": [{"type": "text", "text": "q"}], "time": t_ms}]
    if text:
        rows.append({"type": "context.append_loop_event", "time": t_ms + 10, "event": {
            "type": "content.part", "turnId": "0", "step": 1, "part": {"type": "text", "text": text}}})
    rows.append({"type": "turn.ended", "turnId": 0, **ended, "time": t_ms + 900})
    return rows


def test_without_an_index_entry_the_reader_reads_this_cwd_session_not_the_newest_other_one(tmp_path):
    home = tmp_path / "kimi-home"
    since = time.time()
    t = int(since * 1000) + 100
    # 이 노드의 세션 — 403 으로 닫혔다
    _wire(home, "wd_004_verifier_c350c4b92021", "a", _turn(t, {"reason": "failed", "error": {
        "code": "provider.auth_error", "message": "403 Your current subscription does not have access"}}), since + 1)
    # 사용자가 다른 곳에서 쓰는 kimi 대화 — 더 최근에 쓰였다
    _wire(home, "wd_my-project_6b0a812ef2ed", "b", _turn(t + 500, {"reason": "completed"}, text="SOMEONE ELSE"), since + 5)
    # 색인에는 아직 이 세션이 없다(다른 세션만 있다)
    (home / "session_index.jsonl").write_text(json.dumps({
        "sessionId": "session_b", "sessionDir": str(home / "sessions" / "wd_my-project_6b0a812ef2ed" / "session_b"),
        "workDir": str(OTHER)}) + "\n", encoding="utf-8")
    ans = asrc.read(asrc.spec_for(None, command="kimi"), env={"KIMI_CODE_HOME": str(home)},
                    home=tmp_path / "home", cwd=CWD, since=since)
    assert ans is not None and ans.state == asrc.ERROR, ans
    assert "provider.auth_error" in ans.error and "SOMEONE ELSE" not in (ans.text or "")


def test_a_folder_name_with_spaces_matches_kimi_s_hyphenated_session_dir(tmp_path):
    home = tmp_path / "kimi-home"
    since = time.time()
    _wire(home, "wd_my-project_6b0a812ef2ed", "c", _turn(int(since * 1000) + 100, {"reason": "completed"}, text="MINE"),
          since + 1)
    ans = asrc.read(asrc.spec_for(None, command="kimi"), env={"KIMI_CODE_HOME": str(home)},
                    home=tmp_path / "home", cwd=OTHER, since=since)
    assert ans is not None and ans.complete and ans.text == "MINE"


def test_no_session_of_this_folder_means_no_answer_rather_than_someone_else_s(tmp_path):
    home = tmp_path / "kimi-home"
    since = time.time()
    _wire(home, "wd_other_0123456789ab", "d", _turn(int(since * 1000) + 100, {"reason": "completed"}, text="OTHER"),
          since + 1)
    ans = asrc.read(asrc.spec_for(None, command="kimi"), env={"KIMI_CODE_HOME": str(home)},
                    home=tmp_path / "home", cwd=CWD, since=since)
    assert ans is None


def test_a_scraped_vendor_error_screen_is_recognised():
    screen = ("Error: [provider.auth_error] 403 Your current subscription does not have access to Kimi Code right now.\n"
              "If this persists, run `/export-debug-zip`")
    assert _screen_vendor_error(screen) and "403" in _screen_vendor_error(screen)
    assert _screen_vendor_error("Claude AI usage limit reached|1760000000")
    assert _screen_vendor_error("ANSWERS: 1591; 154.25") is None


# ── 2차 감사 V2-E-7 — 오류 모양의 줄에만 건다 ──────────────────────────────
import asyncio  # noqa: E402

import pytest  # noqa: E402

# 정상 답의 줄 — 예전 판정(줄마다 분류기)은 이 여덟 줄을 전부 인증·쿼터 오류로 읽었다
NORMAL_LINES = [
    "API 호출 한도를 넘지 않게 재시도 간격을 늘렸습니다.",
    "The endpoint returns 403 Forbidden when the token lacks the admin scope.",
    "Rate limiting middleware added (429 on bursts over 100/s).",
    '  File "app/handlers.py", line 429, in handle_upload',
    '  File "auth/check.py", line 403, in verify',
    "사용자별 토큰 제한을 설정 화면에서 바꿀 수 있게 했습니다.",
    "잔량 표시 막대를 헤더에 추가했습니다.",
    "Added a /login route and an unauthorized handler that redirects to it.",
    "Error handling now retries on 429 responses.",
    # 코드 이름(`provider.retry`·`auth.json`)이 분류기 낱말과 한 줄에 있는 정상 답 — 통합 검토에서 오류로 읽혔다
    "The provider.retry option handles rate limit errors gracefully.",
    "Updated auth.json so the 401 handler returns a clear message.",
]
VENDOR_ERROR_LINES = [
    "Error: [provider.auth_error] 403 Your current subscription does not have access to Kimi Code right now.",
    'API Error: 429 {"type":"error","error":{"type":"rate_limit_error"}}',
    "API Error: 401 · Please run /login",
    "Claude AI usage limit reached|1760000000",
    "Invalid API key · Please run /login",
    "⎿  Login expired · Please run /login",
    "■ You've hit your usage limit. Upgrade to Pro or try again later.",
    "auth.login_required",
    "provider.rate_limit_exceeded: slow down",
]


@pytest.mark.parametrize("line", NORMAL_LINES)
def test_a_normal_answer_line_is_not_a_vendor_error(line):
    assert _screen_vendor_error(line) is None
    assert _screen_vendor_error(f"요약입니다.\n{line}\n다음 단계는 테스트입니다.") is None


@pytest.mark.parametrize("line", VENDOR_ERROR_LINES)
def test_a_vendor_error_line_is_recognised(line):
    assert _screen_vendor_error(f"{line}\nIf this persists, run `/export-debug-zip`")


def test_a_final_generic_error_line_is_a_failure_but_a_quoted_one_is_not():
    """kimi 의 빈 완료 화면(V2-E-12 의 스크랩 쪽) — 마지막 줄이 `Error:` 면 벤더가 턴을 오류로 닫은 것이다."""
    assert _screen_vendor_error("Error: model returned an empty response") == "Error: model returned an empty response"
    assert _screen_vendor_error("Error: file not found 는 경로 오타였습니다.\n고쳤습니다.") is None


def _pty_with_screen(monkeypatch, tmp_path, screen: str, row: dict | None = None):
    """리더가 못 찾은 턴 — 스크랩까지 내려가는 send 한 번(배선 검사). 실 TUI 는 안 띄운다.

    턴 표지는 `NONCE` 로 고정한다 — 화면에 친 본문의 메아리(`ECHO`)를 그려 넣을 수 있게.
    """
    from backend.executor.sessions import PtySession
    from backend.terminal import idle
    from backend.terminal import session as term

    class _T:
        id = "t"
        cols, rows = 120, 32
        alive = True
        exit_note = None
        turn = turn_at = None

        def buffer(self):
            return screen

        def subscribe(self):
            return None

        def unsubscribe(self, q):
            return None

    async def wait_idle(session, **kw):
        return "idle"

    monkeypatch.setattr(term, "open_session", lambda argv, **kw: _T())
    monkeypatch.setattr(idle, "wait_idle", wait_idle)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 0.0)
    monkeypatch.setattr(asrc, "read", lambda *a, **k: None)
    monkeypatch.setattr(asrc, "new_turn_nonce", lambda: NONCE)
    row = row or {"id": "kimi", "detect": "kimi", "launch": ["kimi"], "inject": "argv"}
    return asyncio.run(PtySession(row, api_base=None).send("q", {"id": "n"}, tmp_path))


NONCE = "0123456789ab"
ECHO = asrc.with_turn_mark("q", NONCE)
# 2026-09-27 실모델 run bf156f86df16 의 kimi 화면 — 시작 배너와 빈 입력칸, 프롬프트는 한 글자도 안 들어갔다
BANNER = ("\x1b[1;1HA newer version of @moonshot-ai/kimi-code is available (0.34.0 -> 2.1.1).\r\n"
          "Welcome to Kimi Code!\r\nSend /help for help information.\r\n"
          "Directory: C:\\Users\\Public\\nabla-exec\\run\\003_solver_kimi\r\n"
          + "\u2500" * 40 + "\r\n> \r\nK3 thinking: high  context: 0% (0/1M)\r\n")


def test_send_fails_a_scraped_vendor_error_and_keeps_a_normal_answer(monkeypatch, tmp_path):
    bad = _pty_with_screen(monkeypatch, tmp_path, "\x1b[1;1HError: [provider.auth_error] 403 no access\r\n")
    assert not bad.ok and bad.text == ""
    assert bad.error == "The agent authentication failed. Sign in and try again."
    assert (bad.raw_error or "").startswith("Error: [provider.auth_error]")
    assert bad.failure_class == "auth" and not bad.retryable
    # 정상 답은 친 본문의 메아리 뒤에 온다 — 그 뒤의 줄이 답이다(`high`)
    good = _pty_with_screen(monkeypatch, tmp_path,
                            f"\x1b[1;1H{ECHO}\r\nAPI 호출 한도를 넘지 않게 재시도 간격을 늘렸습니다.\r\n")
    assert good.ok and "한도" in good.text and good.confidence == "high"


def test_a_prompt_that_never_reached_a_vendor_with_a_store_is_a_failure(monkeypatch, tmp_path):
    """저장소 리더가 있는데 표지 턴이 없고 화면에 메아리도 없다 — 배너를 답으로 넘기지 않는다(D116 보강 2026-09-27)."""
    from backend.executor.adapters.base import UNREACHED_ERROR, is_no_retry_error

    res = _pty_with_screen(monkeypatch, tmp_path, BANNER)
    assert not res.ok and res.text == "" and res.error.startswith(UNREACHED_ERROR)
    assert res.confidence == "none" and "Welcome" in (res.screen or "")   # 원 화면은 사람이 볼 수 있게 남는다
    assert not is_no_retry_error(res.error)     # 덜 뜬 TUI 에 먹힌 글자는 같은 터미널에 다시 치면 들어간다


def test_a_vendor_without_a_store_keeps_the_approximate_screen(monkeypatch, tmp_path):
    """리더가 없는 벤더(grok)는 화면 말고 읽을 곳이 없다 — `low` 근사 답은 그대로다(D116)."""
    grok = {"id": "grok", "detect": "grok", "launch": ["grok"], "inject": "argv"}
    res = _pty_with_screen(monkeypatch, tmp_path, "\x1b[1;1H1591\r\n", row=grok)
    assert res.ok and res.text == "1591" and res.confidence == "low"
