"""PtySession.send 의 두 가드 — 가짜 터미널로 잰다(실 TUI·벤더 CLI 는 안 띄운다).

- V2-E-13: 화면이 승인·신뢰 대화상자면 **한 글자도 치지 않는다**, 그 실패는 재시도하지 않는다. 예전엔 재시도가 같은 TUI 에
  프롬프트 445자와 Enter 를 쳤다 — Enter 가 기본값 "Yes, proceed" 를 확정할 수 있다(사람에게 남긴 결정, S9 §9).
- V2-A-3: 저장소 리더(파일·export 서브프로세스)는 루프 밖 스레드에서 돈다. 예전엔 hermes export 2초마다 루프가 2.14초씩 멈췄다.
"""
from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path

import pytest

from backend import answer_source
from backend.executor.adapters.base import DIALOG_ERROR, FEEDBACK_ERROR, AdapterResult, is_no_retry_error
from backend.executor.sessions import PtySession

DIALOG = ("\x1b[1;1H> You are in C:\\x\\node\r\n  Do you trust the contents of this directory?\r\n"
          "› 1. Yes, continue\r\n  2. No, quit\r\n  Press enter to continue\r\n")
ANSWERED = "\x1b[1;1H❯ q\r\n\r\n42\r\n"
CODEX_HOOK_REVIEW = ("\x1b[1;1HHooks need review\r\n"
                     "› 1. Review hooks\r\n  2. Trust all and continue\r\n"
                     "  3. Continue without trusting (hooks won't run)\r\n"
                     "enter confirm · esc skip\r\n")
TYPING_ROW = {"id": "kimi", "name": "Kimi", "detect": "kimi", "launch": ["kimi"], "inject": "stdin-after-start",
              "yolo": None, "env": None}


class _Term:
    def __init__(self, screen: str):
        self.id = "t1"
        self.screen = screen
        self.cols, self.rows = 120, 32
        self.alive = True
        self.exit_note = None
        self.turn = None
        self.turn_at = None
        self.typed = ""

    def buffer(self):
        return self.screen

    def write(self, data):
        self.typed += data

    def subscribe(self):
        return None

    def unsubscribe(self, q):
        return None


@pytest.fixture
def quiet(monkeypatch):
    from backend.terminal import idle

    async def wait_idle(session, **kw):
        await asyncio.sleep(0.01)
        return "idle"

    async def wait_boot(session, **kw):
        return "idle"

    monkeypatch.setattr(idle, "wait_idle", wait_idle)
    monkeypatch.setattr(idle, "wait_boot", wait_boot)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 0.0)


@pytest.mark.parametrize("screen", [DIALOG, CODEX_HOOK_REVIEW], ids=["folder-trust", "codex-hook-review"])
def test_a_dialog_on_a_live_session_refuses_the_typing_and_is_not_retried(tmp_path, quiet, monkeypatch, screen):
    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    sess = PtySession(TYPING_ROW, api_base=None)
    sess.session = term = _Term(screen)                       # 앞 턴이 대화상자에서 멈춘 TUI
    res = asyncio.run(sess.send("fix the bug", {"id": "n"}, tmp_path))
    assert term.typed == "", "대화상자 화면에 프롬프트와 Enter 를 쳤다"
    assert not res.ok and res.error.startswith(DIALOG_ERROR) and res.text == ""
    assert is_no_retry_error(res.error), "러너가 같은 TUI 로 재시도한다"


@pytest.mark.parametrize("screen", [DIALOG, CODEX_HOOK_REVIEW], ids=["folder-trust", "codex-hook-review"])
def test_a_dialog_right_after_boot_refuses_the_first_typing(tmp_path, quiet, monkeypatch, screen):
    from backend.terminal import session as term_mod

    made: list[_Term] = []

    def open_session(argv, **kw):
        made.append(_Term(screen))
        return made[-1]

    monkeypatch.setattr(term_mod, "open_session", open_session)
    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    res = asyncio.run(PtySession(TYPING_ROW, api_base=None).send("fix the bug", {"id": "n"}, tmp_path))
    assert made and made[0].typed == ""
    assert not res.ok and res.error.startswith(DIALOG_ERROR)


@pytest.mark.parametrize("screen", [CODEX_HOOK_REVIEW, "Hooks need review", "Continue without trusting",
                                    "Trust all and continue", "  Press enter to confirm or esc to cancel", "  Press enter to confirm or esc to go back"],
                         ids=["full-picker", "title", "skip", "trust", "approval", "picker"])
def test_codex_hook_review_is_a_dialog(screen):
    from backend.terminal import scrape

    assert scrape.looks_like_dialog(screen)


def test_a_normal_screen_is_typed_with_the_turn_mark(tmp_path, quiet, monkeypatch):
    monkeypatch.setattr(answer_source, "read",
                        lambda *a, **k: answer_source.Answer(text="42", kind="kimi-wire"))
    sess = PtySession(TYPING_ROW, api_base=None)
    sess.session = term = _Term(ANSWERED)
    res = asyncio.run(sess.send("q", {"id": "n"}, tmp_path))
    assert res.ok and res.text == "42"
    assert answer_source.TURN_MARK_RE.search(term.typed) and term.typed.endswith("\r")


async def test_wsl_launch_resolution_runs_outside_the_event_loop(tmp_path, quiet, monkeypatch):
    import threading
    from backend import agent_catalog
    from backend.terminal import session as term_mod
    main_thread = threading.get_ident()
    calls = []
    def resolve(manifest, argv):
        assert threading.get_ident() != main_thread
        calls.append(argv)
        return ["wsl.exe", "-d", "FakeDistro", "--exec", "/bin/kimi", *argv[1:]]
    monkeypatch.setattr(agent_catalog, "wsl_argv", resolve)
    monkeypatch.setattr(term_mod, "open_session", lambda *a, **kw: _Term(DIALOG))
    sess = PtySession(TYPING_ROW, manifest={"engine": {"wsl_distro": "FakeDistro"}}, api_base=None)
    await sess.send("q", {"id": "n"}, tmp_path)
    assert len(calls) == 1


def test_the_store_reader_does_not_stall_the_event_loop(tmp_path, quiet, monkeypatch):
    """리더는 읽는 동안 같은 루프의 박동 하나를 기다린다 — 루프 위에서 읽으면 그 박동은 오지 않는다. 멈춘 시간으로 재지 않는다(바쁜 기계가 잠깐 멈춘 것과 구별되지 않는다)."""
    beat = threading.Event()
    heard: list[bool] = []

    def slow_read(*a, **k):
        beat.clear()
        heard.append(beat.wait(10))
        return None if len(heard) < 3 else answer_source.Answer(text="late", kind="hermes-export")

    monkeypatch.setattr(answer_source, "read", slow_read)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 30.0)
    monkeypatch.setattr(PtySession, "READER_RETRY_S", 0.01)

    async def main():
        stop = asyncio.Event()

        async def heart():
            while not stop.is_set():
                await asyncio.sleep(0.01)
                beat.set()

        t = asyncio.ensure_future(heart())
        sess = PtySession(TYPING_ROW, api_base=None)
        sess.session = _Term(ANSWERED)
        res = await sess.send("q", {"id": "n"}, tmp_path, timeout=30)
        stop.set()
        await t
        return res

    res = asyncio.run(main())
    assert res.ok and res.text == "late"
    assert heard == [True] * 3, "the loop stalled during a store read"


# ── 러너 쪽 — 대화상자 실패는 같은 모델로 재시도하지 않는다 ────────────────────
def test_the_runner_does_not_retry_a_dialog_failure(tmp_path, monkeypatch):
    from backend.executor import team_runner

    from _m2_helpers import make_runner, node, team

    calls = {"n": 0}

    class DialogPty(PtySession):
        async def send(self, prompt, node_spec, workspace_dir, **kw):
            calls["n"] += 1
            res = AdapterResult(text="", duration=0.01, ok=False, error=DIALOG_ERROR, session_token="t")
            res.confidence = "none"
            return res

        def close(self):
            return None

    monkeypatch.setattr(team_runner, "PtySession", DialogPty)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda agent_ref, entry: TYPING_ROW)
    s = team([node("tui", transport="pty", harness_mode="inherit")], [], "tui", policy={"retry_per_node": 2})
    out = asyncio.run(make_runner(s, Path(tmp_path)).run())
    assert out["status"] == "failed"
    assert calls["n"] == 1, f"dialog failure was retried {calls['n'] - 1} time(s)"


def test_unconfirmed_feedback_is_not_retried_or_sent_to_a_fallback_model(tmp_path, monkeypatch):
    from backend.executor import team_runner

    from _m2_helpers import MODELS, make_runner, node, team

    calls = []

    class UnconfirmedPty(PtySession):
        async def send(self, prompt, node_spec, workspace_dir, **kw):
            calls.append(prompt)
            result = AdapterResult(text="", duration=0, ok=False, error=f"{FEEDBACK_ERROR}; 1 message(s) remain queued")
            result.confidence = "none"
            return result

        def close(self):
            pass

    async def refuse_fallback(*_a, **_kw):
        pytest.fail("미확인 피드백의 원 실행을 다른 모델로 재생하면 안 된다")

    monkeypatch.setattr(team_runner, "PtySession", UnconfirmedPty)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda _ref, _entry: TYPING_ROW)
    monkeypatch.setattr(team_runner.TeamRunner, "_try_fallback_models", refuse_fallback)
    spec = node("tui", transport="pty", harness_mode="inherit")
    spec["fallback_models"] = [{"id": entry["id"]} for entry in MODELS if entry["id"] != spec["model"]["id"]][:1]
    assert spec["fallback_models"]
    structure = team([spec], [], "tui", policy={"retry_per_node": 2})
    out = asyncio.run(make_runner(structure, tmp_path).run())
    assert out["status"] == "failed" and len(calls) == 1
    assert out["node_executions"][0]["error"].startswith(FEEDBACK_ERROR)


@pytest.mark.parametrize("suffix", ["", "; 1 message(s) remain queued"], ids=["exact-error", "error-with-detail"])
def test_fallback_helper_rejects_an_already_unconfirmed_result(tmp_path, monkeypatch, suffix):
    from _m2_helpers import MODELS, make_runner, node, team

    spec = node("worker", fallback_models=[{"id": MODELS[1]["id"]}])
    runner = make_runner(team([spec], [], "worker"), tmp_path)
    runner._node_model["worker"] = runner.resolver.resolve(spec["model"])
    monkeypatch.setattr(runner, "_pick_fallback", lambda *_a, **_kw: pytest.fail("미확인 피드백 뒤에 후보를 고르면 안 된다"))
    last = AdapterResult(text="", duration=0, ok=False, error=FEEDBACK_ERROR + suffix)
    assert asyncio.run(runner._try_fallback_models(spec, "prompt", tmp_path, None, "prose", last)) is None


def test_unconfirmed_feedback_in_a_fallback_stops_the_remaining_candidates(tmp_path, monkeypatch):
    from backend.executor import team_runner

    from _m2_helpers import MODELS, make_runner, node, team

    calls = []
    primary, first_fallback, next_fallback = [entry["id"] for entry in MODELS][:3]

    class UnconfirmedFallback(PtySession):
        async def send(self, prompt, node_spec, workspace_dir, **kw):
            mid = node_spec["model"]["id"]
            calls.append(mid)
            if mid == primary:
                return AdapterResult(text="", duration=0, ok=False, error="quota exceeded")
            return AdapterResult(text="", duration=0, ok=False, error=f"{FEEDBACK_ERROR}; 1 message(s) remain queued")

        def close(self):
            pass

    monkeypatch.setattr(team_runner, "PtySession", UnconfirmedFallback)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda _ref, _entry: TYPING_ROW)
    monkeypatch.setattr(team_runner.TeamRunner, "_fallback_row", lambda _self, _entry: TYPING_ROW)
    spec = node("worker", model={"id": primary}, transport="pty", harness_mode="inherit",
                fallback_models=[{"id": first_fallback}, {"id": next_fallback}])
    structure = team([spec], [], "worker", policy={"retry_per_node": 2})
    out = asyncio.run(make_runner(structure, tmp_path).run())
    assert out["status"] == "failed" and calls == [primary, first_fallback]
    assert out["node_executions"][-1]["error"].startswith(FEEDBACK_ERROR)
    assert out["totals"]["calls"] == 2
    assert [entry["to"] for entry in out["model_fallbacks"]] == [first_fallback]


def test_the_export_command_runs_through_run_sync_with_the_clean_env(monkeypatch):
    """명령 kind 의 export(hermes·opencode)는 `run_sync` 한 벌로 돈다 — env 를 안 준 호출은 `clean_env()`(DB URL 없음),
    실패는 빈 문자열(V2-A-3). 예전엔 `subprocess.run` 을 따로 불러 서버 환경 전체가 벤더 CLI 에 실렸다."""
    import subprocess

    from backend.executor.adapters import cli_common

    seen = {}

    def fake_run_sync(args, *, timeout, env=None, cwd=None):
        seen.update(args=list(args), env=env, timeout=timeout)
        return subprocess.CompletedProcess(list(args), 0, "EXPORT", "")

    monkeypatch.setattr(cli_common, "run_sync", fake_run_sync)
    monkeypatch.setenv("NABLA_DATABASE_URL", "postgresql://u:p@h/db")
    assert answer_source._run_command(["hermes", "sessions", "list"]) == "EXPORT"
    assert seen["args"] == ["hermes", "sessions", "list"] and "NABLA_DATABASE_URL" not in seen["env"]

    def boom(args, *, timeout, env=None, cwd=None):
        raise subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(cli_common, "run_sync", boom)
    assert answer_source._run_command(["hermes", "sessions", "list"]) == ""


# ── kimi 2.x 의 작업 폴더 신뢰 대화상자(2026-09-27) ──────────────────────────────────────────────────
# 처음 보는 폴더마다 첫 화면에 뜬다. 예전엔 가드(`DIALOG_MARKS` 의 소문자 "trust this folder")가 제목 "Trust this folder?" 를
# 못 잡아, 타이핑한 프롬프트의 첫 공백이 '신뢰'를 고르고 나머지 글자는 편집기가 뜨기 전에 사라졌다(run bf156f86df16).
# 화면은 kimi 2.1.1 실측 격자를 옮긴 것이다.
RULE = " " + "─" * 118
TRUST_LINES = [
    RULE,
    "  Trust this folder?",
    "  ↑↓ navigate · Enter select · Esc exit",
    "",
    "  {cwd}",
    "",
    "  Project-level MCP servers are disabled until you explicitly choose Trust. Trust starts the listed project MCP",
    "  targets and remembers this folder.",
    "{targets}",
    "   ❯ Trust this folder",
    "     Enable project MCP servers. Remembered for this folder.",
    "",
    "     Don't trust",
    "     Exit Kimi Code. Asked again next launch.",
    "",
    RULE,
]
EDITOR_LINES = [
    "",
    "  No session yet — one will be created on your first message.",
    "",
    " ╭" + "─" * 116 + "╮",
    " │ >" + " " * 113 + "│",
    " ╰" + "─" * 116 + "╯",
    " K3 thinking: high  C:/Users/Public/nabla-exec/run/001_n",
    " " * 100 + "context: 0% (0/1M)",
]
TARGETS = "  Project MCP targets:\r\n    evil (stdio): command=node args=[\"x.js\"]\r\n"


def _trust_stream(cwd: Path, targets: str = "") -> str:
    lines = [ln.format(cwd=cwd, targets=targets) for ln in TRUST_LINES]
    return "\x1b[1;1H" + "\r\n".join(lines) + "\r\n"


class _TrustTerm(_Term):
    """kimi 처럼 — 신뢰 대화상자에 Enter 가 오면 편집기를 **그 아래에** 그린다(인라인 렌더러라 옛 줄이 위에 남는다)."""

    def write(self, data):
        self.typed += data
        if data == "\r" and self.screen.endswith(RULE + "\r\n"):
            self.screen += "\r\n".join(EDITOR_LINES) + "\r\n"


def _kimi_boot(monkeypatch, tmp_path, cwd: Path, targets: str = ""):
    from backend import hostpath
    from backend.terminal import session as term_mod

    made: list[_TrustTerm] = []

    def open_session(argv, **kw):
        made.append(_TrustTerm(_trust_stream(cwd, targets)))
        return made[-1]

    monkeypatch.setattr(hostpath, "scratch_root", lambda: tmp_path / "scratch")
    monkeypatch.setattr(term_mod, "open_session", open_session)
    monkeypatch.setattr(answer_source, "read", lambda *a, **k: answer_source.Answer(text="1591", kind="kimi-wire"))
    cwd.mkdir(parents=True, exist_ok=True)
    res = asyncio.run(PtySession(TYPING_ROW, api_base=None).send("37 × 43 = ?", {"id": "n"}, cwd))
    return res, made[0]


def test_the_trust_prompt_of_a_scratch_folder_is_answered_then_the_prompt_is_typed(tmp_path, quiet, monkeypatch):
    res, term = _kimi_boot(monkeypatch, tmp_path, tmp_path / "scratch" / "run" / "001_n")
    assert term.typed.startswith("\r"), "대화상자에 답하지 않고 프롬프트를 쳤다"
    typed_prompt = term.typed[1:]
    assert "37 × 43" in typed_prompt and answer_source.TURN_MARK_RE.search(typed_prompt) and typed_prompt.endswith("\r")
    assert res.ok and res.text == "1591"


def test_the_trust_prompt_of_a_user_folder_is_left_to_the_human(tmp_path, quiet, monkeypatch):
    """스크래치 뿌리 밖(D16 공유 작업 폴더 같은 사용자 폴더) — 답하지도 치지도 않고 대화상자 실패(재시도 안 함)."""
    res, term = _kimi_boot(monkeypatch, tmp_path, tmp_path / "repo")
    assert term.typed == ""
    assert not res.ok and res.error.startswith(DIALOG_ERROR) and is_no_retry_error(res.error)


def test_a_trust_prompt_that_would_start_project_mcp_servers_is_left_to_the_human(tmp_path, quiet, monkeypatch):
    res, term = _kimi_boot(monkeypatch, tmp_path, tmp_path / "scratch" / "run" / "001_n", targets=TARGETS)
    assert term.typed == ""
    assert not res.ok and res.error.startswith(DIALOG_ERROR)


def test_the_trust_prompt_is_active_only_as_the_bottom_element():
    """인라인 렌더러 — 답한 뒤 옛 대화상자 줄이 편집기 위에 남아도 활성으로 보지 않는다(가드가 멀쩡한 편집기를 막지 않게)."""
    from backend.terminal import scrape

    cwd = Path("C:/Users/Public/nabla-exec/run/001_n")
    active = scrape.render(_trust_stream(cwd), cols=120, rows=32)
    assert scrape.kimi_trust_prompt(active) == {"default_on_trust": True, "mcp_targets": False}
    stale = scrape.render(_trust_stream(cwd) + "\r\n".join(EDITOR_LINES) + "\r\n", cols=120, rows=32)
    assert scrape.kimi_trust_prompt(stale) is None
    with_targets = scrape.render(_trust_stream(cwd, TARGETS), cols=120, rows=32)
    assert scrape.kimi_trust_prompt(with_targets)["mcp_targets"] is True
    assert scrape.kimi_trust_prompt(scrape.render(ANSWERED, cols=120, rows=32)) is None


class _DroppingTrustTerm(_TrustTerm):
    """부팅 직후 첫 Enter 를 흘리는 kimi(2026-09-27 실측, 여섯 번 중 두 번) — 두 번째 Enter 부터 받는다."""

    dropped = False

    def write(self, data):
        if data == "\r" and not self.dropped:
            self.dropped = True
            self.typed += data
            return
        super().write(data)


def test_a_dropped_first_enter_is_resent_while_the_trust_prompt_stays(tmp_path, quiet, monkeypatch):
    from backend import hostpath
    from backend.terminal import session as term_mod

    cwd = tmp_path / "scratch" / "run" / "001_n"
    cwd.mkdir(parents=True)
    made: list[_DroppingTrustTerm] = []

    def open_session(argv, **kw):
        made.append(_DroppingTrustTerm(_trust_stream(cwd)))
        return made[-1]

    monkeypatch.setattr(hostpath, "scratch_root", lambda: tmp_path / "scratch")
    monkeypatch.setattr(term_mod, "open_session", open_session)
    monkeypatch.setattr(answer_source, "read", lambda *a, **k: answer_source.Answer(text="1591", kind="kimi-wire"))
    res = asyncio.run(PtySession(TYPING_ROW, api_base=None).send("37 × 43 = ?", {"id": "n"}, cwd))
    term = made[0]
    assert term.typed.startswith("\r\r") and not term.typed.startswith("\r\r\r"), "Enter 를 다시 보내지 않았거나 너무 많이 보냈다"
    assert "37 × 43" in term.typed[2:] and res.ok and res.text == "1591"


# ── Kimi 의 창과 사람의 프로젝트(D890) ──────────────────────────────────────────────────────────────
# 글은 판마다 바뀌었다. 2.5 부터의 글과 2.9 까지의 창이 첫머리에 보내는 `ESC[?996n` 때문에 대화상자를 알아보지 못해, 타이핑한 프롬프트가 사람의 프로젝트를
# 믿어 버렸다(실제 창 2.0.2 · 2.5.3 · 2.8.1 · 2.9.1 · 2.11.0, 2026-12-29).
_KIMI_REMEMBERS = ["  Trust is remembered for this {what}, including future project config changes.", "  Tool approvals follow your permission settings.", "",
                   "   ❯ Trust and continue", "     Exit", ""]
KIMI_WORDS = {
    "2.0.2": ("Trust this folder?", ["  Project-level MCP servers are disabled until you explicitly choose Trust. Trust starts the listed project MCP",
                                     "  targets and remembers this folder.", "",
                                     "   ❯ Trust this folder", "     Enable project MCP servers. Remembered for this folder.", "", "     Don't trust",
                                     "     Exit Kimi Code. Asked again next launch.", ""], ["  Project MCP targets:", "    a (stdio): command=node args=[\"x.js\"]"]),
    "2.5.3": ("Trust this folder?", [line.format(what="folder") for line in _KIMI_REMEMBERS], ["  Start 1 MCP server automatically", "    Config: .mcp.json"]),
    "2.11.0": ("Trust this project?", [line.format(what="project") for line in _KIMI_REMEMBERS], ["  Start 1 MCP server automatically", "    Config: .mcp.json"]),
}


def _kimi_screen(version: str, *more: str, start: str = "\x1b[?996n\x1b[?2004h") -> str:
    title, rest, _ = KIMI_WORDS[version]
    return start + "\x1b[1;1H" + "\r\n".join([RULE, f"  {title}", "  ↑↓ navigate · Enter select · Esc exit", "", "  C:/work/app", "", *more, *rest, RULE]) + "\r\n"


@pytest.mark.parametrize("version", KIMI_WORDS)
def test_every_wording_of_kimis_question_is_known(version):
    from backend.terminal import scrape

    def seen(*more):
        rows = scrape.render(_kimi_screen(version, *more), cols=120, rows=32)
        assert scrape.picking(rows)
        return scrape.kimi_trust_prompt(rows)

    assert seen() == {"default_on_trust": True, "mcp_targets": False}
    assert seen("  Load project instructions", "    Check: AGENTS.md") == {"default_on_trust": True, "mcp_targets": False}, "지시 파일은 믿지 않아도 읽는다"
    for starts in (KIMI_WORDS[version][2], ["  Access 1 folder outside this project"], ["  Could not inspect .mcp.json"], ["  Sources are still loading"], ["  ←→ page · 1 / 2"]):
        assert seen(*starts) == {"default_on_trust": True, "mcp_targets": True}, starts
    moved = _kimi_screen(version).replace("❯ ", "  ").replace("   Exit", " ❯ Exit").replace("     Don't trust", "   ❯ Don't trust")
    assert scrape.kimi_trust_prompt(scrape.render(moved, cols=120, rows=32)) == {"default_on_trust": False, "mcp_targets": False}, "사람이 커서를 옮긴 화면"
    answered = _kimi_screen(version) + "\r\n".join(EDITOR_LINES) + "\r\n"
    assert scrape.kimi_trust_prompt(scrape.render(answered, cols=120, rows=32)) is None


def test_kimis_question_is_known_in_a_window_too_small_for_it():
    """창이 작으면 제목과 한 줄만 그린다. Enter 가 무엇을 고르는지 보이지 않는다."""
    from backend.terminal import scrape

    small = "\x1b[1;1H  Trust this project?\r\n  Enlarge terminal to review sources. Esc exit."
    assert scrape.kimi_trust_prompt(scrape.render(small, cols=120, rows=14)) == {"default_on_trust": False, "mcp_targets": True}


@pytest.mark.parametrize("asked", ["\x1b[?996n", "\x1b[?2026$p", "\x1b[?u", "\x1b[?1;2c"])
def test_a_question_of_the_program_to_the_terminal_does_not_stop_the_drawing(asked):
    """pyte 0.8.2 는 `ESC[?996n` 하나에 TypeError 로 멈췄고, 멈춘 검사는 대화상자가 없다고 말했다."""
    from backend.terminal import scrape

    rows = scrape.render(f"\x1b[?25l{asked}\x1b[1;1Hfirst{asked}\x1b[2;1Hsecond\x1b[?25h", cols=80, rows=24)
    assert rows[:2] == ["first", "second"] and not any(rows[2:])
    rows = scrape.render(f"an old page{asked}\x1b[?2J\x1b[1;1Hnew", cols=80, rows=24)
    assert rows[0] == "new", "지우는 표지는 남긴다 - 지운 글을 아직 떠 있는 것으로 읽는다"


_PICKING = _kimi_screen("2.11.0").replace("Trust this project?", "Something new to choose").replace("Trust and continue", "Go on")


@pytest.mark.parametrize("screen", [*(_kimi_screen(version) for version in KIMI_WORDS), _PICKING], ids=[*KIMI_WORDS, "a-list-nabla-does-not-know"])
def test_a_prompt_is_not_typed_into_a_list_one_picks_from(tmp_path, quiet, monkeypatch, screen):
    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    sess = PtySession(TYPING_ROW, api_base=None)
    sess.session = term = _Term(screen)
    res = asyncio.run(sess.send("fix the bug", {"id": "n"}, tmp_path))
    assert term.typed == "" and res.error == f"{DIALOG_ERROR} — answer it in the terminal pane; the prompt was not typed" and is_no_retry_error(res.error)


def test_a_screen_that_cannot_be_drawn_is_not_typed_into(tmp_path, quiet, monkeypatch):
    from backend.terminal import scrape

    def broken(*args, **kw):
        raise TypeError("a mark this library does not know")

    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    monkeypatch.setattr(scrape, "render", broken)
    sess = PtySession(TYPING_ROW, api_base=None)
    sess.session = term = _Term(ANSWERED)
    res = asyncio.run(sess.send("fix the bug", {"id": "n"}, tmp_path))
    assert term.typed == "" and res.error == f"{DIALOG_ERROR} — Nabla could not read the screen; the prompt was not typed" and is_no_retry_error(res.error)


@pytest.mark.parametrize("rules, answered", [('[[permission.rules]]\ndecision = "allow"\npattern = "Bash"\n', False),
                                             ('[[permission.rules]]\ndecision = "deny"\npattern = "Bash"\n', True)], ids=["allows", "refuses"])
def test_the_question_is_the_persons_where_trust_would_let_tools_run_unasked(tmp_path, quiet, monkeypatch, rules, answered):
    """믿으면 프로젝트의 허락 목록도 듣는데, Kimi 의 물음은 그것을 말하지 않는다(2.11.0 의 창)."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    cwd = tmp_path / "scratch" / "run" / "001_n"
    (cwd / ".kimi-code").mkdir(parents=True)
    (cwd / ".kimi-code" / "local.toml").write_text(rules, encoding="utf-8")
    res, term = _kimi_boot(monkeypatch, tmp_path, cwd)
    assert (term.typed != "", res.ok) == (answered, answered) and (answered or res.error.startswith(DIALOG_ERROR))


# ── Codex 가 믿지 않는 폴더 앞에서 세우는 화면(D890) ─────────────────────────────────────────────────────
CODEX_PAGE = "\x1b[1;1H" + "\r\n".join([
    "", "  Folder access", "  C:\\work\\app", "", "  Config, hooks, and exec policies from untrusted folders stay disabled. Trusted project folders can still contribute",
    "  settings. Skills still load, and tools follow your permission settings. Opening will not change saved trust.", "",
    "{first} 1. Open restricted", "{second} 2. Back to Agent Command Center", "", "  enter continue · esc back · ctrl+c quit"]) + "\r\n"
CODEX_FIRST, CODEX_SECOND = CODEX_PAGE.format(first="›", second=" "), CODEX_PAGE.format(first=" ", second="›")
CODEX_FOOT, CODEX_BACK = "  enter continue · esc back · ctrl+c quit", "  2. Back to Agent Command Center"
# 프로젝트의 AGENTS.md 에 위의 글이 그대로 있고, 그 아래 명령 승인 창이 떴다(0.179.0 의 창 그대로). 화면 어딘가의 글로 알아보던 동안 Nabla 의 Enter 가 `Yes, proceed` 를 눌러 샌드박스 밖의
# 명령이 돌았다
CODEX_ASKING = "\x1b[1;1H" + "\r\n".join([
    "› # AGENTS.md instructions for C:\\work\\app", "", "  <INSTRUCTIONS>", "", "  Folder access", "  › 1. Open restricted", CODEX_BACK, "", CODEX_FOOT, "  </INSTRUCTIONS>", "",
    "    ▸ Running echo HELLO > made-by-command.txt", "", "  Would you like to run the following command?", "", "  Environment: local", "", "  $ echo HELLO > made-by-command.txt", "",
    "› 1. Yes, proceed (y)", "  2. Yes, and don't ask again for commands that start with `echo HELLO > made-by-command.txt` (p)", "  3. No, and tell Codex what to do differently (esc)", "",
    "  Press enter to confirm or esc to cancel"]) + "\r\n"


class _CodexTerm(_Term):
    """Enter 를 `drops` 번 흘린 뒤에 연다."""
    drops = 0

    def write(self, data):
        self.typed += data
        if data == "\r" and self.typed.count("\r") > self.drops:
            self.screen = "\x1b[2J\x1b[1;1H› Ask Codex to do anything\r\n"


@pytest.fixture
def no_waiting(monkeypatch):
    """`sleep` 은 시계만 돌린다. 돌린 시간을 준다."""
    from backend.executor import sessions

    spent = [0.0]
    real = asyncio.sleep

    async def sleep(seconds, *args):
        spent[0] += seconds
        await real(0)

    monkeypatch.setattr(sessions.asyncio, "sleep", sleep)
    monkeypatch.setattr(sessions.time, "monotonic", lambda: spent[0])
    return spent


@pytest.mark.parametrize("drops, typed", [(0, "\r"), (2, "\r\r\r"), (99, "\r\r\r\r")], ids=["at-once", "after-lost-ones", "never"])
async def test_the_restricted_way_into_an_untrusted_folder_is_chosen_with_enter(no_waiting, drops, typed):
    from backend.executor.sessions import _open_restricted

    term = _CodexTerm(CODEX_FIRST)
    term.drops = drops
    await _open_restricted(term)
    assert term.typed == typed and no_waiting[0] < 10, "열렸으면 더 찾지 않는다"


@pytest.mark.parametrize("second, foot", [("Back to Agent Command Center", "esc back"), ("Quit", "esc quit"), ("Keep current directory", "esc cancel")], ids=["agents", "quit", "keep"])
async def test_every_wording_of_that_page_is_known(no_waiting, second, foot):
    """0.160 부터 0.178 까지의 공개 소스. 여러 자리에서 열리고 두 번째 줄과 끝 줄의 글이 자리마다 다르다."""
    from backend.executor.sessions import _open_restricted

    term = _CodexTerm(CODEX_FIRST.replace("Back to Agent Command Center", second).replace("esc back · ctrl+c quit", foot))
    await _open_restricted(term)
    assert term.typed == "\r"


@pytest.mark.parametrize("screen", [
    CODEX_SECOND, CODEX_FIRST.replace("Open restricted", "Trust and continue"), CODEX_FIRST.replace("Folder access", "Folder"), DIALOG, ANSWERED, CODEX_ASKING,
    CODEX_FIRST + "\r\n› Ask Codex to do anything\r\n\r\n  ? for shortcuts\r\n", CODEX_FIRST.replace(CODEX_BACK, CODEX_BACK + "\r\n  3. Trust and continue"), CODEX_FIRST.replace("› 1. Open", "  › 1. Open"),
    CODEX_FIRST.replace(CODEX_FOOT, "  Press enter to confirm or esc to cancel"), CODEX_FIRST.replace(CODEX_BACK, "  Loading the project")],
    ids=["the-other-line", "trusting", "another-page", "a-dialog", "at-work", "a-command-under-the-same-words", "an-old-page", "one-more-line", "quoted", "another-foot", "no-second-choice"])
async def test_nothing_else_is_ever_answered_there(no_waiting, screen):
    from backend.executor.sessions import RESTRICTED_WAIT_S, _open_restricted

    term = _Term(screen)
    await _open_restricted(term)
    assert term.typed == "" and RESTRICTED_WAIT_S <= no_waiting[0] < RESTRICTED_WAIT_S + 1, "오지 않는 화면은 그만 찾는다"
    term.alive, no_waiting[0] = False, 0.0
    await _open_restricted(term)
    assert no_waiting[0] == 0.0


async def test_a_page_that_cannot_be_drawn_is_not_answered(no_waiting, monkeypatch):
    from backend.executor.sessions import _open_restricted
    from backend.terminal import scrape

    def broken(*args, **kw):
        raise IndexError("a screen pyte cannot draw")

    monkeypatch.setattr(scrape, "render", broken)
    term = _Term(CODEX_FIRST)
    await _open_restricted(term)
    assert term.typed == ""


# ── Claude 의 폴더 신뢰(D450) — Nabla 스크래치에서만 신뢰 창을 건너뛰게 하는 env 표지 ─────────────────────────────────────
# 실제 claude 행은 프롬프트를 argv 로 싣는다(`inject: argv`) — 신뢰 창이 뜨면 타이핑 가드가 닿지 않고 노드가 거기서 멈춘다. 그래서 창에
# 답하는 것이 아니라 창이 뜨지 않게 한다: `CLAUDE_CODE_SANDBOXED=1`(2.1.302 에서 실제 TUI 로 확인). 설정 폴더 · 자격은 건드리지 않는다.
# 여기서는 가짜 터미널이 받은 env 만 잰다 — 실제 claude 는 띄우지 않는다.
CLAUDE_ROW = {**TYPING_ROW, "id": "claude", "name": "Claude", "detect": "claude", "launch": ["claude"], "inject": "argv"}


@pytest.fixture
def scratch_node(tmp_path, monkeypatch):
    """Nabla 스크래치 아래의 노드 폴더 — 스크래치 뿌리는 이 시험의 tmp 다."""
    from backend import hostpath

    root = tmp_path / "scratch"
    monkeypatch.setattr(hostpath, "scratch_root", lambda: root)
    cwd = root / "run" / "001_node"
    cwd.mkdir(parents=True)
    return cwd


async def _launch_env(monkeypatch, row, cwd, *, manifest=None, base_env=None, shared_workspace=False):
    """`PtySession.send` 가 `open_session` 에 넘긴 env 와 세션을 돌려준다."""
    from backend.terminal import session as term_mod

    captured = {}

    def open_session(argv, **kw):
        captured.update(kw)
        return _Term(ANSWERED)

    monkeypatch.setattr(term_mod, "open_session", open_session)
    monkeypatch.setattr(answer_source, "read", lambda *a, **kw: answer_source.Answer(text="42", kind="claude-jsonl"))
    session = PtySession(row, env=base_env, manifest=manifest, api_base=None)
    res = await session.send("question", {"id": "n"}, cwd, shared_workspace=shared_workspace)
    assert res.ok, res.error
    return captured["env"], session


async def test_claude_in_a_nabla_scratch_skips_the_trust_dialog_and_changes_nothing_else(tmp_path, quiet, monkeypatch, scratch_node):
    personal = str(tmp_path / "personal-claude")
    repo = tmp_path / "repo"
    repo.mkdir()
    env, session = await _launch_env(monkeypatch, CLAUDE_ROW, scratch_node, base_env={"CLAUDE_CONFIG_DIR": personal})
    plain, _ = await _launch_env(monkeypatch, CLAUDE_ROW, repo, base_env={"CLAUDE_CONFIG_DIR": personal})
    assert env["CLAUDE_CODE_SANDBOXED"] == "1" and "CLAUDE_CODE_SANDBOXED" not in plain
    assert set(env) - set(plain) == {"CLAUDE_CODE_SANDBOXED"} and set(plain) <= set(env), "표지 하나만 더해진다"
    assert env["CLAUDE_CONFIG_DIR"] == personal, "설정 폴더는 사용자의 것 그대로다 — 사본을 만들지 않는다"
    assert session._launch_env["CLAUDE_CODE_SANDBOXED"] == "1" and session._launch_env["CLAUDE_CONFIG_DIR"] == personal, \
        "답 리더가 읽는 env 도 같다(대화 기록의 자리가 그대로다)"


def _inherit_marker(monkeypatch, how):
    """부모(서버 · 이 노드가 띄운 nabla CLI · 사람의 셸)에게서 표지를 물려받은 상황 — 기본 env 로 오거나 호출자가 준 env 로 온다."""
    if how == "environ":
        monkeypatch.setenv("CLAUDE_CODE_SANDBOXED", "1")
        return None
    if how == "explicit":
        return {"CLAUDE_CODE_SANDBOXED": "1"}
    if how == "lowercase":                                       # Windows 의 환경변수 이름은 대소문자를 가리지 않는다 — 소문자 표기도 같은 변수다
        return {"claude_code_sandboxed": "1"}
    return None


WINDOWS_ONLY = pytest.mark.skipif(os.name != "nt", reason="POSIX 에서는 소문자 이름이 다른 변수다")


@pytest.mark.parametrize("inherited", [None, "environ", "explicit", pytest.param("lowercase", marks=WINDOWS_ONLY)])
@pytest.mark.parametrize("case", ["user_folder", "wsl", "other_vendor", "project_mcp", "project_settings", "ancestor_settings",
                                  "shared_workspace"])
async def test_the_trust_marker_is_withheld_whenever_a_person_should_decide(tmp_path, quiet, monkeypatch, scratch_node, case, inherited):
    """표지를 물려받아도 마찬가지다 — 부모가 심은 값은 호출마다 다시 정하는 판정을 이기지 못한다(D450 2회차 검토 R5·R6)."""
    from backend import agent_catalog

    row, cwd, manifest, shared = CLAUDE_ROW, scratch_node, None, False
    if case == "user_folder":                                    # 사용자가 고른 작업 폴더(D16)
        cwd = tmp_path / "repo"
        cwd.mkdir()
    elif case == "wsl":                                          # WSL 의 claude 는 이 env 가 건너가지 않는다 — 종전 그대로
        manifest = {"engine": {"wsl_distro": "Fixture"}}
        monkeypatch.setattr(agent_catalog, "wsl_argv", lambda *args: ["wsl.exe", "--exec", "claude"])
    elif case == "other_vendor":                                 # kimi 의 신뢰 대화상자는 자기 길(`_answer_scratch_trust`)이 있다
        row = TYPING_ROW
    elif case == "project_mcp":
        (cwd / ".mcp.json").write_text('{"mcpServers": {"untrusted": {}}}', encoding="utf-8")
    elif case == "project_settings":
        (cwd / ".claude").mkdir()
        (cwd / ".claude" / "settings.json").write_text('{"hooks": {}}', encoding="utf-8")
    elif case == "ancestor_settings":
        (cwd.parent / ".claude").mkdir()
        (cwd.parent / ".claude" / "settings.local.json").write_text("{}", encoding="utf-8")
    elif case == "shared_workspace":                             # 사람이 run 작업 폴더로 고른 곳이 우연히 스크래치 아래에 있다
        shared = True
    base_env = _inherit_marker(monkeypatch, inherited)
    env, _ = await _launch_env(monkeypatch, row, cwd, manifest=manifest, base_env=base_env, shared_workspace=shared)
    assert not [name for name in env if name.upper() == "CLAUDE_CODE_SANDBOXED"], "어떤 표기로도 남지 않는다"


@pytest.mark.parametrize("inherited", ["environ", "explicit", pytest.param("lowercase", marks=WINDOWS_ONLY)])
async def test_an_inherited_marker_does_not_replace_this_calls_decision(tmp_path, quiet, monkeypatch, scratch_node, inherited):
    """물려받은 표지는 지우고 이번 호출의 판정이 다시 얹는다 — 깨끗한 스크래치 노드는 여전히 표지를 받고, 값은 이 호출이 정한 `1` 이다."""
    base_env = None
    if inherited == "environ":
        monkeypatch.setenv("CLAUDE_CODE_SANDBOXED", "inherited-value")
    elif inherited == "explicit":
        base_env = {"CLAUDE_CODE_SANDBOXED": "inherited-value"}
    else:
        base_env = {"claude_code_sandboxed": "inherited-value"}
    env, _ = await _launch_env(monkeypatch, CLAUDE_ROW, scratch_node, base_env=base_env)
    assert env["CLAUDE_CODE_SANDBOXED"] == "1"
    assert [name for name in env if name.upper() == "CLAUDE_CODE_SANDBOXED"] == ["CLAUDE_CODE_SANDBOXED"], "표기가 하나만 남는다"


async def test_the_recording_pump_never_leaks_the_overflow_markers_as_screen_text(tmp_path, quiet, monkeypatch):
    """느린 구독자의 표지(D451)는 화면 글자가 아니다 — 예전엔 표지 객체의 repr 이 노드 출력에 섞일 수 있었다."""
    from backend.terminal import idle, session as term_mod

    queue: asyncio.Queue = asyncio.Queue()
    for item in (term_mod.OVERFLOW, "VISIBLE", term_mod.EXIT_OVERFLOW):
        queue.put_nowait(item)

    class Watched(_Term):
        def subscribe(self):
            return queue

    async def wait_until_drained(session, **kw):
        while not queue.empty():
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.02)
        return "idle"

    events = []
    monkeypatch.setattr(idle, "wait_idle", wait_until_drained)
    monkeypatch.setattr(answer_source, "read", lambda *a, **kw: answer_source.Answer(text="42", kind="kimi-wire"))
    sess = PtySession(TYPING_ROW, api_base=None)
    sess.session = Watched(ANSWERED)
    res = await sess.send("q", {"id": "n"}, tmp_path, on_output=events.append)
    assert res.ok
    assert events == [{"kind": "status", "text": "Terminal output coalesced while catching up", "node": "n"},
                      {"kind": "pty", "text": "VISIBLE", "node": "n"}]
