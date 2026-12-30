"""PTY 층 — 세션 · 유휴 감지 · 주입 · 화면 스크랩 (D107).

**실 에이전트를 안 띄운다.** 세션 테스트는 그 호스트의 셸(cmd/sh)만 쓰고, 스크랩은
합성 스트림으로 잰다. 살아 있는 에이전트로는 수동 실측을 따로 했다 —
2026-08-26 `opencode --prompt "What is 7 times 6? …"` → 화면 5행에 `42`, confidence `high`.

여기서 잠그는 것은 **이 층이 조용히 틀리는 방식**이다: 죽은 세션을 유휴로 세는 것,
통짜 가로줄을 못 알아보는 것, 여러 줄 프롬프트가 첫 줄에서 제출되는 것, 고아 터미널.
"""
from __future__ import annotations

import asyncio
import heapq
import itertools
import os
import subprocess
import sys
import threading
import time

import pytest

from backend.terminal import idle, inject, scrape
from backend.terminal import session as term

WINDOWS = sys.platform == "win32"

# 그 호스트에서 "한 줄 찍고 끝나는" 명령. 에이전트가 아니라 셸이라 밀폐가 유지된다.
ECHO = ["cmd", "/c", "echo", "hello-pty"] if WINDOWS else ["sh", "-c", "echo hello-pty"]
SLEEP = ["cmd", "/c", "ping", "-n", "6", "127.0.0.1"] if WINDOWS else ["sh", "-c", "sleep 5"]


async def _drain(s, timeout=15.0):
    q = s.subscribe()
    try:
        while True:
            chunk = await asyncio.wait_for(q.get(), timeout=timeout)
            if chunk is None:
                return
    except asyncio.TimeoutError:
        return
    finally:
        s.unsubscribe(q)


# ── 세션 ──────────────────────────────────────────────────────────────
@pytest.mark.skipif(WINDOWS, reason="POSIX PTY")
def test_posix_pty_releases_both_descriptors_even_when_launch_fails(tmp_path, monkeypatch):
    import pty

    opened = []
    original = pty.openpty

    def capture():
        pair = original()
        opened.extend(pair)
        return pair

    monkeypatch.setattr(pty, "openpty", capture)
    for _ in range(3):
        with pytest.raises(FileNotFoundError):
            term._PosixPty(["no-such-pty-command"], str(tmp_path), {}, 80, 24)
        for fd in opened:
            with pytest.raises(OSError):
                os.fstat(fd)
        opened.clear()
    session = term.TerminalSession(ECHO, cwd=tmp_path, env={}).start()
    session._reader.join(3)
    assert not session._reader.is_alive()
    for fd in opened:
        with pytest.raises(OSError):
            os.fstat(fd)
    with open(os.devnull) as reused:
        session.close(wait=True)
        session._pty.close()
        os.fstat(reused.fileno())


@pytest.mark.skipif(WINDOWS, reason="POSIX PTY")
def test_posix_pty_handles_short_writes_and_split_utf8_through_eof(tmp_path, monkeypatch):
    text = "한글🙂" * 500
    pty = term._PosixPty(SLEEP, str(tmp_path), {}, 80, 24)
    try:
        received = bytearray()
        chunks = iter([bytes([byte]) for byte in "한🙂".encode()] + [b"\xe2", b"", b""])

        def short_write(fd, data):
            received.extend(data[:7])
            return len(data[:7])

        with monkeypatch.context() as patch:
            patch.setattr(os, "write", short_write)
            patch.setattr(os, "read", lambda fd, size: next(chunks))
            pty.write(text)
            assert received == text.encode()
            assert [pty.read() for _ in range(3)] == ["한", "🙂", "\ufffd"]
            with pytest.raises(EOFError):
                pty.read()
    finally:
        pty.terminate(True)
        term._finish_close(pty)
    assert pty._master == -1


@pytest.mark.asyncio
async def test_terminal_input_is_ordered_off_the_event_loop_and_writer_exits(tmp_path):
    release = threading.Event()
    entered = asyncio.Event()
    loop = asyncio.get_running_loop()
    writes = []

    class SlowPty:
        def write(self, data):
            assert threading.current_thread() is not threading.main_thread()
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(3)
            writes.append(data)

    session = term.TerminalSession(ECHO, cwd=tmp_path, env={})
    session._pty = SlowPty()
    first = session.write("한" * 10000)
    await asyncio.wait_for(entered.wait(), 2)
    second = session.write("🙂")
    assert not first.done() and not second.done()
    release.set()
    await asyncio.gather(asyncio.wrap_future(first), asyncio.wrap_future(second))
    assert writes == ["한" * 10000, "🙂"]
    session.close(wait=True)
    session._writer.join(2)
    assert not session._writer.is_alive()


def test_a_session_runs_and_its_output_reaches_the_buffer():
    async def go():
        s = term.open_session(ECHO, label="echo")
        try:
            await _drain(s)
            assert "hello-pty" in s.buffer()
            assert s.alive is False
        finally:
            term.registry.close(s.id)
    asyncio.run(go())


def test_an_empty_argv_is_refused_rather_than_spawning_a_shell():
    with pytest.raises(term.SessionError):
        term.TerminalSession([], cwd=term.Path("."))


def test_a_command_that_does_not_exist_says_so(tmp_path):
    with pytest.raises(term.SessionError):
        term.open_session(["definitely-not-a-real-command-xyz"], cwd=tmp_path)


def test_the_default_cwd_is_a_scratch_workspace_not_the_home_tree():
    """홈 트리 안에서 띄우면 벤더 CLI 가 조상 md 를 자동으로 읽는다(불변식 7)."""
    async def go():
        s = term.open_session(ECHO)
        try:
            assert s.cwd.is_dir()
            assert "nabla-term-" in s.cwd.name
        finally:
            term.registry.close(s.id)
    asyncio.run(go())


def test_the_environment_has_no_api_keys(monkeypatch):
    """이 층이 띄우는 것은 대개 승인 우회 플래그로 도는 에이전트다."""
    monkeypatch.setenv("SOMEVENDOR_API_KEY", "sk-should-not-leak")
    async def go():
        s = term.open_session(ECHO)
        try:
            assert "SOMEVENDOR_API_KEY" not in s.env
        finally:
            term.registry.close(s.id)
    asyncio.run(go())


def test_a_subscriber_gets_the_chunks_and_then_the_end_marker():
    async def go():
        s = term.open_session(ECHO, label="echo")
        q = s.subscribe()
        try:
            saw_data, saw_end = False, False
            for _ in range(200):
                chunk = await asyncio.wait_for(q.get(), timeout=15)
                if chunk is None:
                    saw_end = True
                    break
                saw_data = True
            assert saw_data and saw_end
        finally:
            term.registry.close(s.id)
    asyncio.run(go())


def test_closing_reaps_the_process():
    """고아 터미널은 이 층에서 가장 비싼 사고다 — 모델을 계속 부를 수 있다."""
    async def go():
        s = term.open_session(SLEEP, label="sleep")
        await asyncio.sleep(0.6)
        assert s.alive
        term.registry.close(s.id)
        assert s.alive is False
        assert term.registry.get(s.id) is None
    asyncio.run(go())


def test_close_all_reports_how_many_it_closed():
    async def go():
        a = term.open_session(SLEEP, agent_id="x")
        b = term.open_session(SLEEP, agent_id="x")
        c = term.open_session(SLEEP, agent_id="y")
        try:
            assert term.registry.close_all(agent_id="x") == 2
            assert term.registry.get(c.id) is not None
        finally:
            term.registry.close_all()
        assert a.alive is False and b.alive is False and c.alive is False
    asyncio.run(go())


# ── 유휴 감지 ─────────────────────────────────────────────────────────
def test_a_dead_terminal_is_not_idle():
    """죽어서 조용한 것과 다 해서 조용한 것은 다음 행동이 정반대다."""
    async def go():
        s = term.open_session(ECHO)
        try:
            await _drain(s)
            assert s.alive is False
            assert await idle.wait_idle(s, quiet_ms=0, timeout=2) == "exited"
        finally:
            term.registry.close(s.id)
    asyncio.run(go())


def test_a_live_quiet_terminal_is_idle():
    async def go():
        s = term.open_session(SLEEP)
        try:
            why = await idle.wait_idle(s, quiet_ms=300, timeout=20)
            assert why == "idle" and s.alive
        finally:
            term.registry.close(s.id)
    asyncio.run(go())


# ── 주입 ──────────────────────────────────────────────────────────────
ROW_ARGV = {"id": "a", "launch": ["a"], "inject": "argv", "yolo": ["--yolo"]}
ROW_FLAG = {"id": "b", "launch": ["b"], "inject": "flag-prompt"}
ROW_SEP = {"id": "c", "launch": ["c"], "inject": "argv", "inject_separator": "--"}
ROW_TYPE = {"id": "d", "launch": ["d"], "inject": "stdin-after-start"}
ROW_HOSTED = {"id": "e", "launch": [], "inject": "stdin-after-start", "orca_hosted": True}


def test_argv_mode_puts_the_prompt_in_the_argv():
    assert inject.launch_argv(ROW_ARGV, "hi", yolo=False) == ["a", "hi"]


def test_the_yolo_flag_is_opt_in_not_automatic():
    """승인 우회는 그 에이전트가 승인 없이 파일을 고친다는 뜻이다 — 부르는 쪽이 정한다."""
    assert inject.launch_argv(ROW_ARGV, "hi", yolo=False) == ["a", "hi"]
    assert inject.launch_argv(ROW_ARGV, "hi", yolo=True) == ["a", "--yolo", "hi"]


def test_a_separator_ends_option_parsing_before_the_prompt():
    assert inject.launch_argv(ROW_SEP, "-x", yolo=False) == ["c", "--", "-x"]


def test_flag_mode_names_the_flag():
    assert inject.launch_argv(ROW_FLAG, "hi", yolo=False) == ["b", "--prompt", "hi"]


def test_typing_mode_launches_an_empty_tui():
    """뜨고 나서 넣는 갈래 — argv 에 질문을 붙이면 두 번 들어간다."""
    assert inject.launch_argv(ROW_TYPE, "hi", yolo=False) == ["d"]
    assert inject.needs_typing(ROW_TYPE["inject"]) is True
    assert inject.needs_typing(ROW_ARGV["inject"]) is False


def test_a_harness_that_only_runs_inside_orca_says_so():
    with pytest.raises(ValueError, match="Orca"):
        inject.launch_argv(ROW_HOSTED, "hi")


def test_a_single_line_prompt_is_typed_plainly():
    assert inject.keystrokes("hello") == "hello\r"


def test_a_multi_line_prompt_is_bracketed_so_it_is_not_submitted_early():
    """TUI 는 개행을 전송으로 읽는다 — 안 감싸면 첫 줄에서 제출된다."""
    ks = inject.keystrokes("line one\nline two")
    assert ks.startswith(inject.PASTE_START) and inject.PASTE_END + "\r" == ks[-len(inject.PASTE_END) - 1:]
    assert "line one\nline two" in ks


@pytest.mark.parametrize("text, typed", [
    ("a\x1b[201~\rb", "a[201~\nb"),                                       # 붙여넣기를 끝내고 스스로 보낸다
    ("a\x1b[13;28;13;1;0;1_b\nc", "a[13;28;13;1;0;1_b\nc"),                # Windows 콘솔에서는 이것이 진짜 Enter 다
    ("a\x9b201~b\nc", "a201~b\nc"), ("one\x03\x04\x7f\x08\ntwo", "one\ntwo"), ("tab\there\nand 한글 → ✓", "tab\there\nand 한글 → ✓")],
    ids=["ends-the-paste", "a-real-enter", "the-one-letter-form", "ctrl-c-and-others", "words-stay"])
def test_what_is_written_in_a_prompt_presses_no_key(text, typed):
    """앞 단계의 답이나 파일의 글도 여기로 온다. 글 안의 제어 문자는 창에서 글이 아니라 키다."""
    assert inject.keystrokes(text) == f"{inject.PASTE_START}{typed}{inject.PASTE_END}\r"
    assert inject.keystrokes(text.replace("\n", " ").replace("\r", " "), submit=False) == typed.replace("\n", " ")


def test_keystrokes_without_submit_leave_the_enter_to_the_user():
    """설치·로그인 명령은 프롬프트에 놓기만 한다(S12) — `submit=False` 는 CR 을 안 붙이고, 여러 줄이면 paste 괄호는 그대로다."""
    assert inject.keystrokes("npm i -g @openai/codex", submit=False) == "npm i -g @openai/codex"
    ks = inject.keystrokes("line one\nline two", submit=False)
    assert ks == inject.PASTE_START + "line one\nline two" + inject.PASTE_END
    assert not ks.endswith("\r")
    assert inject.keystrokes("hello") == "hello\r"                      # 기본은 옛 동작 그대로


class _Pane:
    """프로그램이 터미널에 한 말과, 거기 친 글."""
    alive, last_output = True, 0.0

    def __init__(self, said):
        self.said, self.typed = said, ""

    def buffer(self):
        return self.said

    def write(self, data):
        self.typed += data


@pytest.mark.parametrize("said, wrapped", [
    ("\x1b[?2004h\x1b[1;1H> ", True), ("\x1b[1;1H> ", False), ("", False),
    ("\x1b[?2004h> \x1b[?2004l", False), ("\x1b[?2004h\x1b[?2004l\x1b[?2004h> ", True)], ids=["takes-pastes", "never-said", "silent", "stopped", "again"])
def test_one_line_is_pasted_where_the_program_takes_pastes(said, wrapped):
    """Kimi 는 사람보다 빠르게 친 글을 붙여넣은 것으로 보고 바로 뒤의 Enter 를 줄바꿈으로 받았다. 한 줄짜리 일감은 입력 칸에 남은 채 보내지지 않았다(2.11.0 의 창)."""
    pane = _Pane(said)
    asyncio.run(inject.type_prompt(pane, "fix the bug", wait_boot=False))
    assert pane.typed == (f"{inject.PASTE_START}fix the bug{inject.PASTE_END}\r" if wrapped else "fix the bug\r")
    pane.typed = ""
    asyncio.run(inject.type_prompt(pane, "npm i -g tool", wait_boot=False, submit=False))
    assert pane.typed == "npm i -g tool", "셸에 놓아 두기만 하는 명령은 그대로다"


def test_shell_mode_is_an_explicit_flag_not_an_empty_argv():
    """셸 모드의 argv 는 한 자리(`shell_argv`)에서 오고 절대 비지 않는다 — 빈 argv 의 거절은 그대로다."""
    assert term.shell_argv("win32")[0] == "powershell"
    assert term.shell_argv("linux", {"SHELL": "/bin/zsh"}) == ["/bin/zsh"]
    assert term.shell_argv("darwin", {}) == ["/bin/zsh", "-l"]          # macOS 의 터미널은 로그인 셸이다
    assert term.shell_argv("darwin", {"SHELL": "/opt/homebrew/bin/fish"}) == ["/opt/homebrew/bin/fish", "-l"]
    assert term.shell_argv("darwin", {"SHELL": "/opt/homebrew/bin/nu"}) == ["/opt/homebrew/bin/nu"]
    assert all(term.shell_argv(p, {}) for p in ("win32", "linux", "darwin"))
    with pytest.raises(term.SessionError):
        term.TerminalSession([], cwd=term.Path("."))


# ── 스크랩 ────────────────────────────────────────────────────────────
E = chr(27)


def _at(row: int, col: int, text: str) -> str:
    """절대 커서 위치로 칠한다 — 현대 TUI 가 실제로 하는 방식이다."""
    return f"{E}[{row};{col}H{text}"


def test_absolute_cursor_painting_is_read_as_a_screen_not_as_lines():
    """줄 기반 스크랩이 여기서 빈 문자열을 냈다(2026-08-26 opencode 실측)."""
    stream = E + "[2J" + _at(2, 4, "What is 7 times 6?") + _at(5, 7, "42")
    out = scrape.answer(stream, prompt="What is 7 times 6?", cols=80, rows=24)
    assert out["confidence"] == "high"
    assert out["text"] == "42"


def test_a_full_width_rule_cuts_the_status_bar_off():
    """`_body()` 가 박스를 벗겨 가로줄이 빈 문자열이 되던 버그를 잠근다."""
    stream = (E + "[2J" + _at(2, 4, "the question") + _at(4, 7, "the answer")
              + _at(10, 1, "╹" + "▀" * 60)
              + _at(11, 1, "C:\\some\\path        18.5K (2%)  ctrl+p commands"))
    out = scrape.answer(stream, prompt="the question", cols=80, rows=24)
    assert out["text"] == "the answer"
    # 화면 전체는 그대로 남는다 — 우리가 자른 것만 보여 주면 잘못 자른 걸 알 수 없다
    assert "ctrl+p commands" in out["screen"]


def test_a_marker_line_is_treated_as_chrome():
    stream = (E + "[2J" + _at(2, 4, "q") + _at(4, 4, "▣  Build · model · 7.7s")
              + _at(6, 4, "real answer"))
    assert scrape.answer(stream, prompt="q", cols=80, rows=24)["text"] == "real answer"


def test_the_left_rail_is_stripped_so_the_echo_is_findable():
    """레일을 안 벗기면 메아리 줄이 장식으로 분류돼 경계를 못 찾는다."""
    stream = E + "[2J" + _at(2, 1, "┃  the question") + _at(4, 1, "┃  the answer")
    out = scrape.answer(stream, prompt="the question", cols=80, rows=24)
    assert out["confidence"] == "high" and out["text"] == "the answer"


def test_an_empty_screen_says_none_rather_than_pretending():
    out = scrape.answer(E + "[2J", cols=80, rows=24)
    assert out["confidence"] == "none" and out["text"] == ""


def test_without_a_prompt_echo_the_confidence_drops():
    stream = E + "[2J" + _at(2, 4, "some output")
    out = scrape.answer(stream, prompt="a question never echoed", cols=80, rows=24)
    assert out["confidence"] == "low"
    assert "some output" in out["text"]


# ── 세션 꼬리표 · 턴 신호 (S3 console-grid, 2026-09-04) ──────────────────
def test_a_session_carries_its_run_and_node_tags_in_info(tmp_path):
    """화면이 "이 run 의 이 노드" 로 세션을 고른다 — agent_id 만으로는 같은 에이전트의 두 노드를 못 가른다."""
    plain = term.TerminalSession(ECHO, cwd=tmp_path)
    assert plain.info()["run_id"] is None and plain.info()["node_id"] is None
    assert plain.info()["turn"] is None and plain.info()["turn_at"] is None
    tagged = term.TerminalSession(ECHO, cwd=tmp_path, run_id="run-1", node_id="implementer")
    info = tagged.info()
    assert info["run_id"] == "run-1" and info["node_id"] == "implementer"


def test_a_run_session_lists_every_node_that_sent_it_a_turn(tmp_path):
    """`session_scope: run` 의 다음 노드도 같은 세션을 쓴다 — 목록에 그 노드가 붙어야 화면이 그 노드의 pane 에 세션을 고른다."""
    shared = term.TerminalSession(ECHO, cwd=tmp_path, run_id="run-1", node_id="writer")
    assert shared.info()["node_ids"] == ["writer"]
    shared.bind_node("reviewer")
    shared.bind_node("writer")
    shared.bind_node("reviewer")
    shared.bind_node(None)
    assert shared.info()["node_ids"] == ["writer", "reviewer"]
    assert shared.info()["node_id"] == "writer", "꼬리표는 세션을 연 노드 그대로다"


def test_a_person_session_never_binds_to_a_node(tmp_path):
    """사람 · 연결이 연 세션은 run 이 없다 — 노드를 붙여도 목록이 비어 있어야 노드 pane 이 그 셸에 붙지 않는다."""
    person = term.TerminalSession(ECHO, cwd=tmp_path, agent_id="claude")
    person.bind_node("reviewer")
    assert person.info()["node_ids"] == [] and person.info()["run_id"] is None


def test_turn_signals_map_to_working_and_waiting(tmp_path):
    """훅의 start/stop 이 턴 상태가 된다. 그 밖의 값은 거절 — 조용히 아무것도 안 되면 훅 오타를 못 잡는다."""
    s = term.TerminalSession(ECHO, cwd=tmp_path)
    s.set_turn("start")
    assert s.info()["turn"] == "working" and s.info()["turn_at"] is not None
    s.set_turn("stop")
    assert s.info()["turn"] == "waiting"
    with pytest.raises(term.SessionError):
        s.set_turn("bogus")


# ── S9 — 미리 정한 id · extra argv · turn 분기 · 훅 argv (D111, 2026-09-07) ─────────────────
def test_a_pre_assigned_session_id_is_kept(tmp_path):
    """러너는 id 를 띄우기 전에 정한다 — 훅 argv 와 `NABLA_TERMINAL_ID` 가 같은 id 를 들어야 한다."""
    s = term.TerminalSession(ECHO, cwd=tmp_path, session_id="abc123def456")
    assert s.id == "abc123def456"
    assert term.TerminalSession(ECHO, cwd=tmp_path).id != term.TerminalSession(ECHO, cwd=tmp_path).id
    opened = term.open_session(ECHO, cwd=tmp_path, session_id="pre-assigned-01")
    try:
        assert term.registry.get("pre-assigned-01") is opened
    finally:
        term.registry.close(opened.id)


def test_extra_argv_lands_before_the_separator_and_prompt():
    """`extra` 는 yolo 뒤·구분자 앞이다 — 구분자 뒤에 두면 옵션이 아니라 프롬프트가 된다. `extra_head` 는 `launch[0]` 바로 뒤."""
    assert inject.launch_argv(ROW_SEP, "hi", yolo=False, extra=["--settings", "{}"]) == ["c", "--settings", "{}", "--", "hi"]
    assert inject.launch_argv(ROW_ARGV, "hi", yolo=True, extra=["--session-id", "u"]) == ["a", "--yolo", "--session-id", "u", "hi"]
    hermes = {"id": "hermes", "launch": ["hermes", "--tui"], "inject": "hermes-query"}
    assert inject.launch_argv(hermes, None, yolo=False, extra_head=["--profile", "personal"], extra=["-x"]) == \
        ["hermes", "--profile", "personal", "--tui", "-x"]
    assert inject.launch_argv(ROW_ARGV, "hi", yolo=False) == ["a", "hi"], "extra 를 안 주면 옛 argv 그대로"


# ── 유휴 판정은 주입한 시계로 잰다 ─────────────────────────────────────
# `wait_idle` 의 판정(훅을 믿는다 · 훅이 유실됐다고 보고 정적으로 돌아간다 · 부팅 침묵은 세지 않는다)은 시간의 함수다. 진짜 PTY 의 출력 박자(`ping` 은 1초에 한 줄)와
# 스폰 지연에 기대 "0.6초 이상 걸렸다" 를 재면 호출이 0.2초만 늦어도 깨진다 - CI 에서 여러 PR 이 이 시험으로 빨갰고, 한계를 늘리는 것(T-14)은 같은 병을 늦출 뿐이었다.
# 그래서 시계를 주입한다: 잠은 자지 않고 시계만 앞으로 가며, 예약한 일(훅 신호 · 출력)은 그 시각을 지날 때 돈다. 늘 같은 순서로 일어나고 러너가 얼마나 바쁜지와 무관하다.
# 진짜 PTY 로 도는 시험은 `test_a_live_quiet_terminal_is_idle` 과 아래의 부팅 침묵 시험이고, 그쪽은 시간이 아니라 사건(stdin 한 줄)으로 순서를 정한다.
_real_sleep = asyncio.sleep       # 주입 시계가 양보할 때 쓴다 - 아래에서 바꾸는 것은 `idle.asyncio` 뿐이라 이 이름은 진짜로 남는다
EPS = 1e-6                        # 부동소수 오차 - 0.1 을 일곱 번 더한 값이 0.7 에 딱 안 맞는다


class _Clock:
    """`time.time()` · `asyncio.sleep()` 을 대신하는 주입 시계 - 잠은 자지 않고 시계만 앞으로 간다."""

    def __init__(self, start=100.0):
        self.now = float(start)
        self._queue = []
        self._seq = itertools.count()

    def time(self):
        return self.now

    def at(self, delay, fn):
        """`delay` 초 뒤에 `fn` 이 돈다 - 그 시각을 지나는 잠 안에서(예약 순서대로)."""
        heapq.heappush(self._queue, (self.now + delay, next(self._seq), fn))

    async def sleep(self, delay):
        end = self.now + max(float(delay), 0.0)
        while self._queue and self._queue[0][0] <= end:
            when, _seq, fn = heapq.heappop(self._queue)
            self.now = max(self.now, when)
            fn()
        self.now = end
        await _real_sleep(0)          # 양보 한 번 - 시계가 간 만큼 다른 코루틴도 한 번 돈다


class _Patched:
    """진짜 모듈을 감싸 몇 이름만 바꾼다 - 나머지는 진짜 모듈로 간다."""

    def __init__(self, real, **names):
        self._real = real
        self.__dict__.update(names)

    def __getattr__(self, name):
        return getattr(self._real, name)


class _FakePty:
    """읽기 스레드도 자식도 없는 가짜 PTY - `alive` 만 참이게 한다(`_emit` 과 `set_turn` 은 진짜 세션 코드가 돈다)."""

    def isalive(self):
        return True

    def terminate(self, force=False):
        pass


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    # 세션(`started_at` · `last_output_at` · `turn_at`)과 판정(`idle_ms` · 상한)이 같은 시계를 읽어야 한다
    monkeypatch.setattr(idle, "time", _Patched(time, time=c.time, monotonic=c.time))
    monkeypatch.setattr(idle, "asyncio", _Patched(asyncio, sleep=c.sleep))
    monkeypatch.setattr(term, "time", _Patched(time, time=c.time, monotonic=c.time))
    return c


def _quiet_session(tmp_path):
    """띄우지 않은 세션 + 가짜 PTY - `clock` 을 쓰는 시험에서만 부른다(시각 칸이 주입 시계의 값으로 시작한다)."""
    s = term.TerminalSession(ECHO, cwd=tmp_path, env={})
    s._pty = _FakePty()
    return s


def _wait(clock, s, **kw):
    """`wait_idle` 을 돌리고 (이유, 주입 시계로 잰 경과)를 돌려준다."""
    async def go():
        t0 = clock.time()
        why = await idle.wait_idle(s, **kw)
        return why, clock.time() - t0
    return asyncio.run(go())


def test_wait_idle_returns_when_the_turn_hook_says_stop(clock, tmp_path):
    """훅이 이 턴의 끝을 말하면 정적과 무관하게 `turn` 이다."""
    s = _quiet_session(tmp_path)
    clock.at(0.3, lambda: s.set_turn("start"))
    clock.at(0.6, lambda: s.set_turn("stop"))
    why, took = _wait(clock, s, quiet_ms=60_000, timeout=15, since=clock.time())
    assert why == "turn"
    assert 0.6 - EPS <= took < 1.0       # stop 이 오는 시각(0.6) 바로 다음 둘러보기에서 돌아온다 - 정적(60초)이나 상한(15초)이 아니다


def test_a_stale_turn_signal_from_the_previous_turn_is_ignored(clock, tmp_path):
    """직전 턴의 `waiting` 이 남아 있어도 `turn_at < since` 면 이 턴의 것이 아니다 - 옛 규칙(정적)으로 판정한다."""
    s = _quiet_session(tmp_path)
    s.set_turn("stop")                    # 직전 턴이 남긴 신호
    asyncio.run(clock.sleep(0.05))        # 새 턴은 그 뒤에 시작한다
    since = clock.time()
    # stall_ms 를 짧게 - 글자가 한 번도 안 그려진 턴은 부팅 가드가 `stall_ms` 까지 기다린다
    why, _took = _wait(clock, s, quiet_ms=300, timeout=20, since=since, stall_ms=700)
    assert why == "idle" and s.alive      # 옛 `waiting` 으로 `turn` 이 되지 않는다
    # 대조 - 이 턴 안에서 온 `stop` 은 받아들인다. 위의 `idle` 이 신호를 아예 안 봐서 나온 것이 아님을 보인다
    s.set_turn("stop")
    assert _wait(clock, s, quiet_ms=300, timeout=20, since=since, stall_ms=700)[0] == "turn"


def test_a_lost_stop_hook_falls_back_to_quiet_after_the_stall_grace(clock, tmp_path):
    """`start` 는 왔는데 `stop` 이 안 오면 `stall_ms` 의 정적 뒤 옛 규칙으로 돌아간다 - timeout 까지 매달리지 않는다."""
    s = _quiet_session(tmp_path)
    since = clock.time()
    s.set_turn("start")
    why, took = _wait(clock, s, quiet_ms=300, timeout=20, since=since, stall_ms=700)
    assert why == "idle"
    assert 0.7 - EPS <= took < 1.0        # 정적이 stall_ms(0.7초)에 닿을 때까지는 훅을 믿고 기다리고, 닿자마자 돌아온다(상한 20초까지 안 간다)


@pytest.mark.parametrize("quiet_before_wait", [0.0, 0.5, 0.75, 1.0])
@pytest.mark.parametrize("has_text", [False, True], ids=["booting", "rendered"])
def test_the_stall_grace_also_counts_the_quiet_before_the_wait(clock, tmp_path, quiet_before_wait, has_text):
    """유예는 마지막 출력부터 흐른다 - `wait_idle` 을 부르기 전에 지난 정적도 센다. 글자가 그려진 화면이든(유실된 훅) 아직 부팅 중이든(첫 글자 전)
    경계는 같은 `stall_ms` 이고, 경계를 넘긴 뒤에는 한 번도 더 자지 않는다."""
    s = _quiet_session(tmp_path)
    since = clock.time()
    asyncio.run(clock.sleep(0.5))
    s._emit("ready\r\n" if has_text else "\x1b[2J\x1b[H")      # 마지막 출력 - 글자이거나, 글자 없는 화면 지우기(부팅 중)
    s.set_turn("start")
    asyncio.run(clock.sleep(quiet_before_wait))                   # 호출 전에 이미 흐른 정적
    why, took = _wait(clock, s, quiet_ms=250, timeout=20, poll=0.125, since=since, stall_ms=750)
    assert why == "idle"
    # 1/8초 눈금은 이진 부동소수로 정확하다 - 경계를 근사 없이 잰다. 경계 뒤에 한 번 더 잤다면 0.125 가 남는다
    assert took == max(0.0, 0.75 - quiet_before_wait)
    assert s.turn == "working" and s.turn_at == since + 0.5, "no stop hook was delivered"


def test_the_stall_grace_is_counted_from_the_last_output(clock, tmp_path):
    """"정적" 은 마지막 출력부터 센다 - 기다리기 시작한 때부터가 아니다. 일하는 TUI 는 계속 그리므로 그 사이를 유실로 읽지 않는다."""
    s = _quiet_session(tmp_path)
    clock.at(0.4, lambda: s._emit("thinking...\r\n"))
    since = clock.time()
    s.set_turn("start")
    why, took = _wait(clock, s, quiet_ms=300, timeout=20, since=since, stall_ms=700)
    assert why == "idle"
    assert 1.1 - EPS <= took < 1.4        # 0.4(마지막 출력) + 0.7(stall_ms) - 시작부터 셌다면 0.7 에 끝났을 것이다


def test_without_since_wait_idle_is_the_old_quiet_rule(clock, tmp_path):
    """`since` 를 안 주면 훅 신호를 안 본다 - 훅이 없는 벤더와 `wait_boot` 의 길, 바이트 동일한 옛 동작."""
    s = _quiet_session(tmp_path)
    s.set_turn("start")                   # `start` 가 와 있어도 `since` 가 없으면 `stop` 을 기다리지 않는다
    why, took = _wait(clock, s, quiet_ms=300, timeout=20)
    assert why == "idle"
    assert 0.3 - EPS <= took < 0.5        # 정적 0.3초면 끝난다


# ── 훅은 argv 로만 ────────────────────────────────────────────────────
CLAUDE_ROW = {"id": "claude", "detect": "claude", "launch": ["claude"], "inject": "argv", "yolo": ["--dangerously-skip-permissions"]}
CODEX_ROW = {"id": "codex", "detect": "codex", "launch": ["codex"], "inject": "argv", "yolo": ["--dangerously-bypass-approvals-and-sandbox"]}
HERMES_ROW = {"id": "hermes", "detect": "hermes", "launch": ["hermes", "--tui"], "inject": "hermes-query", "yolo": ["--yolo"]}
KIMI_ROW = {"id": "kimi", "detect": "kimi", "launch": ["kimi"], "inject": "stdin-after-start", "yolo": ["--yolo"]}


def _snapshot(root):
    return sorted(str(p) for p in root.rglob("*"))


def test_turn_hook_args_are_argv_only_and_touch_no_settings_file(tmp_path, monkeypatch):
    import json

    from backend.terminal import hooks

    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    before = _snapshot(home)
    claude = hooks.turn_args(CLAUDE_ROW, "sid1", api_base="http://127.0.0.1:8000", python="C:/py/python.exe")
    assert claude[0] == "--settings"
    settings = json.loads(claude[1])
    start = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]
    stop = settings["hooks"]["Stop"][0]["hooks"][0]
    assert start["command"] == "C:/py/python.exe" and "hooks.py" in start["args"][1]
    assert start["args"][-2:] == ["sid1", "UserPromptSubmit"] and stop["args"][-2:] == ["sid1", "Stop"]
    assert "PostToolUse" in settings["hooks"], "도구 실행 사이에도 피드백을 받는다"
    codex = hooks.turn_args(CODEX_ROW, "sid1", api_base="http://127.0.0.1:8000", python="C:/py/python.exe")
    assert codex[0] == "-c" and codex[1].startswith("notify=[")
    assert json.loads(codex[1][len("notify="):])[-2:] == ["sid1", "stop"]
    assert hooks.turn_args(HERMES_ROW, "sid1", api_base="http://127.0.0.1:8000") == []
    assert hooks.turn_args(KIMI_ROW, "sid1", api_base="http://127.0.0.1:8000") == []
    assert _snapshot(home) == before, "훅은 argv 다 — settings 파일에 아무것도 쓰지 않는다"


def test_without_an_api_base_no_hook_is_injected(tmp_path):
    from backend.terminal import hooks

    head, tail = hooks.launch_extra(CLAUDE_ROW, None, "sid1", api_base=None, cwd=tmp_path, session_uuid="u-1")
    assert head == [] and tail == ["--session-id", "u-1"], "`nabla run` CLI 는 서버가 아니다 — 훅 없이 유휴 감지"
    head, tail = hooks.launch_extra(CLAUDE_ROW, None, "sid1", api_base="http://127.0.0.1:8000", cwd=tmp_path,
                                    session_uuid="u-1", python="C:/py/python.exe")
    assert tail[0] == "--settings" and tail[-2:] == ["--session-id", "u-1"]


def test_hermes_launch_carries_the_measured_profile_not_a_hardcoded_one(tmp_path):
    from backend.terminal import hooks

    measured = {"engine": {"headless": {"args": ["--profile", "personal", "-z", "{prompt}"]}}}
    head, tail = hooks.launch_extra(HERMES_ROW, measured, "sid1", api_base="http://127.0.0.1:8000", cwd=tmp_path)
    assert head == ["--profile", "personal"] and tail == []
    head, _ = hooks.launch_extra(HERMES_ROW, {"engine": {"headless": {"args": ["-z", "{prompt}"]}}}, "sid1",
                                 api_base=None, cwd=tmp_path)
    assert head == [], "실측에 --profile 이 없으면 옵션 자체를 뺀다 — 이름을 지어내지 않는다"
    assert inject.launch_argv(HERMES_ROW, None, yolo=False, extra_head=["--profile", "personal"])[:3] == \
        ["hermes", "--profile", "personal"], "전역 옵션이라 --tui 앞이어야 한다"


def test_codex_launch_trusts_its_own_cwd_by_argv_only(tmp_path, monkeypatch):
    """폴더 신뢰(design §9.5) — codex 는 `-c projects={…}` 인라인 표로 그 호출에만. config.toml 은 무변경."""
    from backend.terminal import hooks

    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    before = _snapshot(home)
    cwd = tmp_path / "ws" / "node a"
    _, tail = hooks.launch_extra(CODEX_ROW, None, "sid1", api_base=None, cwd=cwd)
    assert tail[0] == "-c" and tail[1].startswith("projects={") and tail[1].endswith('={trust_level="trusted"}}')
    assert str(cwd).replace("\\", "\\\\") in tail[1], "TOML 기본 문자열 — 백슬래시는 이스케이프"
    assert hooks.trust_args(CLAUDE_ROW, cwd) == [] and hooks.trust_args(HERMES_ROW, cwd) == []
    assert _snapshot(home) == before


def _turn_server():
    """훅 스크립트가 닿을 로컬 HTTP 서버 — 받은 POST 를 기록한다."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    got: list[tuple[str, dict]] = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            got.append((self.path, body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    t.start()
    return srv, got


def test_the_codex_notify_payload_argument_is_ignored_by_the_hook_script():
    """codex 는 명령 뒤에 이벤트 JSON 을 인자로 하나 더 붙인다 — 스크립트는 `argv[4:]` 를 버리고 stop 만 보낸다."""
    from backend.terminal import hooks

    srv, got = _turn_server()
    try:
        base = f"http://127.0.0.1:{srv.server_port}"
        payload = '{"type":"agent-turn-complete","last-assistant-message":"x"}'
        rc = hooks.main([base, "sid9", "stop", payload])
        assert rc == 0 and got == [("/api/terminals/sid9/turn", {"state": "stop"})]
        assert hooks.main([base, "sid9", "bogus"]) == 0 and len(got) == 1, "모르는 상태는 안 보내고 0 으로 끝난다"
    finally:
        srv.shutdown()


def test_the_hook_script_posts_start_and_stop_with_stdlib_only(tmp_path):
    """스크립트 갈래를 서브프로세스로 띄운다 — cwd 는 노드 workspace 라 `backend.*` 가 안 보여야 정상이다."""
    import subprocess

    from backend.terminal import hooks

    srv, got = _turn_server()
    try:
        base = f"http://127.0.0.1:{srv.server_port}"
        for state in ("start", "stop"):
            res = subprocess.run(hooks.hook_command(base, "sid7", state), cwd=str(tmp_path),
                                 capture_output=True, text=True, timeout=30)
            assert res.returncode == 0, res.stderr
        assert [b["state"] for _p, b in got] == ["start", "stop"] and all(p == "/api/terminals/sid7/turn" for p, _b in got)
        # 서버가 없어도(옛 프로세스·닫힌 세션) 훅은 0 으로 끝난다 — 에이전트의 턴을 방해하면 안 된다
        res = subprocess.run(hooks.hook_command("http://127.0.0.1:1", "sid7", "stop"), cwd=str(tmp_path),
                             capture_output=True, text=True, timeout=30)
        assert res.returncode == 0
    finally:
        srv.shutdown()


def test_a_quiet_boot_is_not_idle_until_the_first_output(clock, tmp_path):
    """TUI 는 뜨는 동안 몇 초 조용하다 - 그 침묵을 "다 했다" 로 읽으면 빈 화면이 답이 된다(2026-09-07 실팀 1회차)."""
    def boot(session):
        clock.at(0.2, lambda: session._emit("\x1b[2J\x1b[H"))      # ConPTY 가 뜨자마자 내는 화면 지우기 - 출력이지만 글자는 아니다
        clock.at(3.0, lambda: session._emit("late-hello\r\n"))     # 첫 글자는 3초 뒤에 온다

    s = _quiet_session(tmp_path)
    boot(s)
    why, took = _wait(clock, s, quiet_ms=300, timeout=20, since=clock.time())
    assert why == "idle" and "late-hello" in s.buffer()
    assert 3.3 - EPS <= took < 3.6        # 첫 글자(3.0) 뒤의 정적 0.3초 - 처음의 침묵이나 이스케이프(0.2)로 끝나지 않는다
    # since 없이는 옛 규칙 - 침묵 0.3초면 유휴다(호환). 첫 글자는 아직 오지 않았다
    s2 = _quiet_session(tmp_path)
    boot(s2)
    why2, took2 = _wait(clock, s2, quiet_ms=300, timeout=20)
    assert why2 == "idle" and "late-hello" not in s2.buffer()
    assert took2 < 1.0


async def _until(pred, *, timeout=30.0, poll=0.02):
    """사건을 기다린다 - 조건이 참이 되는 순간 돌아온다. 상한은 시험이 멈추지 않게 하는 안전망이지 기대 시간이 아니다."""
    deadline = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < deadline, "the awaited event never happened"
        await asyncio.sleep(poll)


def test_a_quiet_boot_on_a_real_pty_ends_with_the_first_text_not_with_the_clock():
    """같은 약속을 진짜 PTY 로 - 순서를 시간이 아니라 사건이 정한다: 자식은 stdin 에서 한 줄을 받을 때까지 아무 글자도 찍지 않는다."""
    blocked = [sys.executable, "-c", "import sys; sys.stdin.readline(); print('late-hello')"]

    async def go():
        s = term.open_session(blocked)
        try:
            # since 없이는 옛 규칙 - 조용하면 유휴다. 자식이 stdin 에 막혀 있어 글자가 이미 나왔을 수 없다(시간 문턱이 없다)
            assert await idle.wait_idle(s, quiet_ms=300, timeout=60) == "idle"
            assert "late-hello" not in s.buffer()
            waiter = asyncio.ensure_future(idle.wait_idle(s, quiet_ms=300, timeout=60, since=time.time()))
            await asyncio.sleep(1.0)      # 부팅 가드가 침묵을 끝으로 읽는다면 벌써 돌아왔을 시간이다 - 사건이 없으면 돌아오지 않아야 한다
            assert not waiter.done()
            s.write("go\r\n")             # 사건: 이제 자식이 첫 글자를 찍는다
            why = await asyncio.wait_for(waiter, 60)
            assert why in ("idle", "exited")
            await _until(lambda: "late-hello" in s.buffer())     # 마지막 조각은 읽기 스레드가 루프로 넘기는 중일 수 있다 - 사건을 기다린다
        finally:
            term.registry.close(s.id)
    asyncio.run(go())


def test_hook_exec_form_keeps_each_argument_separate():
    """공백이 든 실행 경로도 셸 인용 없이 argv로 보존한다."""
    import json

    from backend.terminal import hooks

    claude = hooks.turn_args(CLAUDE_ROW, "sid1", api_base="http://127.0.0.1:8000/", python="C:/py dir/python.exe")
    hook = json.loads(claude[1])["hooks"]["Stop"][0]["hooks"][0]
    assert hook["command"] == "C:/py dir/python.exe" and hook["args"][-2:] == ["sid1", "Stop"]
    assert hook["args"][0] == "-I" and "hooks.py" in hook["args"][1]


def test_the_terminal_unwraps_npm_cmd_shims_like_the_adapters_do(tmp_path, monkeypatch):
    """실팀 3회차 — codex(.cmd shim)가 여러 줄 프롬프트의 첫 줄만 받았다. 터미널도 어댑터와 같은 규칙으로 shim 을 편다."""
    from backend import _winexec

    seen = {}

    def resolve(args):
        seen["args"] = list(args)
        return ["node.exe", "C:/shim/codex.js", *args[1:]]

    monkeypatch.setattr(_winexec, "resolve", resolve)
    s = term.TerminalSession(["codex", "line one\nline two"], cwd=tmp_path)
    assert s.argv[:2] == ["node.exe", "C:/shim/codex.js"] and s.argv[2] == "line one\nline two"
    assert seen["args"][1] == "line one\nline two"

    class Unsafe(Exception):
        pass

    def refuse(args):
        raise Unsafe("shim keeps cmd.exe")

    monkeypatch.setattr(_winexec, "resolve", refuse)
    with pytest.raises(term.SessionError):
        term.TerminalSession(["codex", "a\nb"], cwd=tmp_path)


def test_the_length_of_a_terminal_command_is_measured_as_it_starts(tmp_path, monkeypatch):
    """찾은 실행 파일과 편 shim 으로 재고, 터미널이 더 넣는 빈칸 하나를 남긴다. 펼 수 없는 shim 은 길이의 문제가 아니다 - 그 까닭은 띄울 때 말한다."""
    from backend import _winexec, hostpath

    monkeypatch.setattr(_winexec, "WINDOWS", True)
    monkeypatch.setattr(hostpath, "resolve_exe", lambda name: "C:/somewhere/" + name + ".exe")
    head = len("C:/somewhere/a.exe ")
    assert term.command_line_problem(["a", "x" * (_winexec.CMDLINE_MAX - head - 1)]) is None
    assert "limit 32,765" in term.command_line_problem(["a", "x" * (_winexec.CMDLINE_MAX - head)])
    monkeypatch.setattr(hostpath, "resolve_exe", lambda name: str(tmp_path / (name + ".cmd")))      # 없는 shim 이라 펼 수 없다
    assert term.command_line_problem(["a", "one line\nanother " + "x" * 40_000]) is None
    assert "through cmd.exe" in term.command_line_problem(["a", "x" * 9_000])


@pytest.mark.skipif(not WINDOWS, reason="Windows command line limit")
def test_the_measured_limit_is_the_one_the_real_terminal_has(tmp_path):
    """판정이 통과시키는 가장 긴 명령은 실제로 뜨고, 한 글자 더 긴 것은 터미널이 띄우지 못한다."""
    from backend import _winexec

    head = [sys._base_executable, "-c", "pass"]                                 # 가상 환경의 python.exe 는 더 긴 명령으로 한 번 더 띄운다
    room = _winexec.CMDLINE_MAX - len(subprocess.list2cmdline(head)) - 1
    longest = next(n for n in range(room, 0, -1) if term.command_line_problem([*head, "x" * n]) is None)
    session = term.TerminalSession([*head, "x" * longest], cwd=tmp_path).start()
    session._reader.join(10)
    session.close(wait=True)
    assert session.exitstatus == 0
    with pytest.raises(term.SessionError):
        term.TerminalSession([*head, "x" * (longest + 1)], cwd=tmp_path).start()


def test_prompt_is_always_data_even_when_it_looks_like_a_cli_flag():
    assert inject.launch_argv(ROW_ARGV, "--help", yolo=False) == ["a", "--", "--help"]
    assert inject.launch_argv(ROW_FLAG, "- item", yolo=False) == ["b", "--prompt=- item"]
    assert inject.launch_argv(ROW_SEP, "--", yolo=False) == ["c", "--", "--"]
    assert inject.launch_argv(ROW_TYPE, "--help", yolo=False) == ["d"]
    with pytest.raises(ValueError):
        inject.launch_argv(ROW_ARGV, "bad\0text")
