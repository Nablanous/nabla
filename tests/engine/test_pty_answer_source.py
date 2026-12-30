"""PTY 답 채널의 리더 — 저장소 캡처 픽스처만 읽는다 (S9, D111). 실 CLI 를 띄우지 않는다.

픽스처(`fixtures/answer_source/`)는 2026-09-07 이 기계에서 잰 줄 모양(S9 design §2.1·§2.2)을 따라 손으로 줄인 것이다 —
토큰·경로·본문은 익명이다. 여기서 잠그는 계약은 하나다: **예외 0, 실패는 `None`, 답은 이 턴의 마지막 assistant 텍스트.**
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from backend import answer_source as asrc, harness_capabilities

FIX = Path(__file__).parent / "fixtures" / "answer_source"
SINCE = 1788775000.0                       # 픽스처 시각(2026-09-07T10:00Z = 1788775200)보다 앞
LATER = 1788775300.0                       # 픽스처 시각보다 뒤 — "옛 세션" 판정용
CWD_IMPL = Path(r"C:\Users\Public\nabla-exec\run1\001_impl")
CWD_DEBUG = Path(r"C:\Users\Public\nabla-exec\run1\002_debug")
CWD_RESEARCH = Path(r"C:\Users\Public\nabla-exec\run1\000_research")
CWD_REVIEW = Path(r"C:\Users\Public\nabla-exec\run1\003_review")
SESSION = "11111111-2222-4333-8444-555555555555"

HERMES_TABLE = """Title                        Workspace          Last Active   ID
──────────────────────────────────────────────────────────────────────────────
## 역할 (Role)                 000_research       2m ago        20260907_100000_abcdef
daily-brief · Sep 07 06:01   —                  14h ago       cron_6c134bbb4964_20260907_055547
"""
OPENCODE_TABLE = """Session ID                      Title                                   Updated
───────────────────────────────────────────────────────────────────────────────
ses_fixture0001                 New session                             7:00 PM · 9/7/2026
ses_older0000                   Greeting prompt test                    9:33 AM · 8/26/2026
"""


def _spec(family: str) -> dict:
    return asrc.spec_for(None, command=family)


def _claude_store(tmp_path: Path, cwd: Path, *, session: str = SESSION, src: str = "claude.jsonl") -> dict[str, str]:
    cfg = tmp_path / "claude-config"
    d = cfg / "projects" / asrc.cwd_slug(cwd)
    d.mkdir(parents=True)
    shutil.copy(FIX / src, d / f"{session}.jsonl")
    return {"CLAUDE_CONFIG_DIR": str(cfg)}


def _codex_store(tmp_path: Path, *, src: str = "codex-rollout.jsonl") -> dict[str, str]:
    home = tmp_path / "codex-home"
    d = home / "sessions" / "2026" / "09" / "07"
    d.mkdir(parents=True)
    shutil.copy(FIX / src, d / "rollout-2026-09-07T10-00-00-01a079fb-1eb8-7fa0-b412-000000000001.jsonl")
    return {"CODEX_HOME": str(home)}


def _kimi_store(tmp_path: Path, cwd: Path, *, src: str = "kimi-wire.jsonl") -> dict[str, str]:
    home = tmp_path / "kimi-home"
    sess = home / "sessions" / "wd_001_impl_abcdef123456" / "session_97b4dc30-0000-4000-8000-000000000001"
    (sess / "agents" / "main").mkdir(parents=True)
    shutil.copy(FIX / src, sess / "agents" / "main" / "wire.jsonl")
    (home / "session_index.jsonl").write_text(json.dumps({
        "sessionId": sess.name, "sessionDir": str(sess), "workDir": str(cwd)}) + "\n", encoding="utf-8")
    return {"KIMI_CODE_HOME": str(home)}


def _runner(table: str, export: str):
    """명령 kind 의 가짜 서브프로세스 — list 면 표, export 면 본문. 실 CLI 는 안 부른다."""
    seen: list[list[str]] = []

    def run(argv, **_kw):
        seen.append(list(argv))
        return table if ("list" in argv) else export

    run.seen = seen                                  # type: ignore[attr-defined]
    return run


# ── 파일 kind ──────────────────────────────────────────────────────────
def test_claude_jsonl_yields_the_last_assistant_turn_as_exact(tmp_path):
    env = _claude_store(tmp_path, CWD_IMPL)
    ans = asrc.read(_spec("claude"), env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=SINCE, session=SESSION)
    assert ans is not None and ans.text == "42" and ans.kind == "claude-jsonl" and ans.confidence == "exact"
    assert ans.session == SESSION and ans.path and ans.path.endswith(f"{SESSION}.jsonl")
    # 파일명이 argv 의 uuid 와 안 맞아도(TUI 가 id 를 못 받은 경우) 같은 slug 아래 최신 파일로 떨어진다
    fallback = asrc.read(_spec("claude"), env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=SINCE, session="not-this-one")
    assert fallback is not None and fallback.text == "42"


def test_codex_rollout_yields_the_last_agent_message_as_exact(tmp_path):
    env = _codex_store(tmp_path)
    ans = asrc.read(_spec("codex"), env=env, home=tmp_path / "home", cwd=CWD_DEBUG, since=SINCE)
    assert ans is not None and ans.text == "3 passed, 0 failed. No defects found." and ans.kind == "codex-rollout"
    # 같은 시각에 도는 **다른** codex 세션(session_meta.cwd 가 다르다)은 답이 아니다
    assert asrc.read(_spec("codex"), env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=SINCE) is None


def test_a_codex_turn_without_task_complete_is_not_an_answer_yet(tmp_path):
    env = _codex_store(tmp_path, src="codex-rollout-incomplete.jsonl")
    ans = asrc.read(_spec("codex"), env=env, home=tmp_path / "home", cwd=CWD_DEBUG, since=SINCE)
    assert ans is not None and not ans.complete and ans.state == asrc.IN_PROGRESS and ans.text == "", "이 턴의 세션이고 아직 도는 중이다"


def test_kimi_wire_is_read_as_exact(tmp_path):
    env = _kimi_store(tmp_path, CWD_IMPL)
    ans = asrc.read(_spec("kimi"), env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=SINCE)
    assert ans is not None and ans.text == "OK" and ans.kind == "kimi-wire", "스트리밍 조각 O·K 를 잇고 think 조각은 뺀다"


def test_a_kimi_turn_without_turn_ended_is_not_an_answer_yet(tmp_path):
    env = _kimi_store(tmp_path, CWD_IMPL, src="kimi-wire-incomplete.jsonl")
    ans = asrc.read(_spec("kimi"), env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=SINCE)
    assert ans is not None and ans.state == asrc.IN_PROGRESS


# ── 명령 kind ──────────────────────────────────────────────────────────
def test_hermes_export_jsonl_is_read_as_exact(tmp_path):
    run = _runner(HERMES_TABLE, (FIX / "hermes-export.jsonl").read_text(encoding="utf-8"))
    ans = asrc.read(_spec("hermes"), env={}, home=tmp_path, cwd=CWD_RESEARCH, since=SINCE, run=run)
    assert ans is not None and ans.text.startswith("Spec:") and ans.kind == "hermes-export"
    assert ans.session == "20260907_100000_abcdef"
    assert run.seen[0][:3] == ["hermes", "sessions", "list"] and "--workspace" in run.seen[0]
    assert run.seen[1][:3] == ["hermes", "sessions", "export"] and "20260907_100000_abcdef" in run.seen[1]


@pytest.mark.parametrize("command, table, export", [
    ("opencode", OPENCODE_TABLE, "opencode-export.txt"), ("hermes", HERMES_TABLE, "hermes-export.jsonl")], ids=["opencode", "hermes"])
def test_the_sessions_are_asked_for_where_the_turn_ran(tmp_path, monkeypatch, command, table, export):
    """OpenCode 의 목록은 서 있는 폴더의 프로젝트 것만 낸다. 서버의 폴더에서 물으면 저장소에서 돈 턴이 없는 것이 된다. 계정이 둘이면 환경도 그 턴의 것이어야 한다."""
    from backend.executor.adapters import cli_common

    where = {"opencode": CWD_REVIEW, "hermes": CWD_RESEARCH}[command]
    asked = []

    def run_sync(args, *, timeout, env=None, cwd=None):
        asked.append((env, cwd))
        out = "" if cwd != where else table if "list" in args else (FIX / export).read_text(encoding="utf-8")
        return subprocess.CompletedProcess(list(args), 0, out, "")

    monkeypatch.setattr(cli_common, "run_sync", run_sync)
    env = {"SECOND_ACCOUNT": "here"}
    ans = asrc.read(_spec(command), env=env, home=tmp_path, cwd=where, since=SINCE)
    assert ans is not None and ans.complete and asked == [(env, where)] * 2


def test_opencode_2_reads_its_sessions_on_a_server_of_its_own(monkeypatch):
    """2.x 의 두 명령은 사람과 함께 쓰는 배경 서버를 띄우지 않고, 사람이 예약한 일도 맡지 않고, 대화가 있던 폴더의 플러그인도 다시 돌리지 않는다."""
    from backend.executor.adapters import cli_common

    asked = []
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    monkeypatch.setattr(cli_common, "run_sync", lambda args, *, env, **_kw: asked.append((args, env)) or subprocess.CompletedProcess(args, 0, "said", ""))
    assert [asrc._run_command(args, env={"A": "1"}) for args in (["opencode", "session", "list"], ["opencode", "export", "ses_1"])] == ["said", "said"]
    assert [args for args, _ in asked] == [["opencode", "session", "list", "--standalone"], ["opencode", "session", "export", "--standalone", "ses_1"]]
    assert all(env["A"] == "1" and json.loads(env["OPENCODE_CONFIG_CONTENT"])["automations"] is False and env["OPENCODE_CONFIG_PROJECT_DISABLE"] == "1" for _, env in asked)


def test_the_hermes_profile_comes_from_the_manifest_not_a_constant():
    manifest = {"engine": {"headless": {"args": ["--profile", "personal", "-z", "{prompt}"]}}}
    spec = asrc.spec_for(manifest, command="hermes")
    assert spec["command"][:3] == ["hermes", "--profile", "personal"]
    assert spec["list"][:3] == ["hermes", "--profile", "personal"]
    assert asrc.spec_for(None, command="hermes")["command"][:2] == ["hermes", "sessions"], "실측이 없으면 옵션 자체를 뺀다"


def test_opencode_export_is_read_as_exact(tmp_path):
    run = _runner(OPENCODE_TABLE, (FIX / "opencode-export.txt").read_text(encoding="utf-8"))
    ans = asrc.read(_spec("opencode"), env={}, home=tmp_path, cwd=CWD_REVIEW, since=SINCE, run=run)
    assert ans is not None and ans.text == "OK" and ans.kind == "opencode-export" and ans.session == "ses_fixture0001"
    # export 가 다른 폴더의 세션이면(같은 이름의 옛 세션) 답이 아니다
    assert asrc.read(_spec("opencode"), env={}, home=tmp_path, cwd=CWD_IMPL, since=SINCE, run=run) is None


def _opencode_2(tmp_path, monkeypatch, messages=slice(None), *, cwd=CWD_REVIEW, **last):
    """2.x 의 `session export`(2.6.7, 2026-12-27 실측을 줄인 것) - 셸을 한 번 부르고 답한 턴이다."""
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: "2.6.7")
    doc = json.loads((FIX / "opencode-2-export.json").read_text(encoding="utf-8"))
    doc["messages"] = doc["messages"][messages]
    doc["messages"][-1].update(last)
    run = _runner(OPENCODE_TABLE, json.dumps(doc))
    return asrc.read(_spec("opencode"), env={}, home=tmp_path, cwd=cwd, since=SINCE, run=run, nonce="0123456789ab")


def test_an_opencode_2_export_is_read_as_exact(tmp_path, monkeypatch):
    """2.x 는 메시지의 꼴이 다르다(`type` 과 `content`, 턴 끝의 `idle`)."""
    ans = _opencode_2(tmp_path, monkeypatch)
    assert ans is not None and (ans.text, ans.state, ans.session) == ("The shell said hi.", asrc.COMPLETE, "ses_fixture0001")
    assert _opencode_2(tmp_path, monkeypatch, cwd=CWD_IMPL) is None, "다른 폴더의 세션이다"


@pytest.mark.parametrize("messages, last, state, text", [
    (slice(3), {}, asrc.COMPLETE, "The shell said hi."),                                         # 벤더가 턴을 닫기 직전에 읽었다
    (slice(3), {"finish": None}, asrc.IN_PROGRESS, ""),                                          # 답을 쓰는 중이다
    (slice(2), {}, asrc.IN_PROGRESS, ""),                                                        # 도구를 부르기 전의 서술은 답이 아니다
    (slice(1), {}, asrc.IN_PROGRESS, ""),
    (slice(4), {"outcome": "failed", "error": {"type": "unknown", "message": "No key"}}, asrc.ERROR, "No key"),
    (slice(4), {"outcome": "interrupted"}, asrc.ERROR, "turn interrupted"),
], ids=["not closed yet", "writing", "tool called", "asked", "failed", "interrupted"])
def test_an_opencode_2_turn_is_an_answer_only_when_it_ended(tmp_path, monkeypatch, messages, last, state, text):
    ans = _opencode_2(tmp_path, monkeypatch, messages, **last)
    assert ans is not None and (ans.state, ans.text or ans.error or "") == (state, text)


# ── 계약: 실패는 None, 예외 0 ──────────────────────────────────────────
def test_a_store_older_than_the_turn_is_ignored(tmp_path):
    env = {**_claude_store(tmp_path, CWD_IMPL), **_codex_store(tmp_path)}
    assert asrc.read(_spec("claude"), env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=LATER, session=SESSION) is None
    assert asrc.read(_spec("codex"), env=env, home=tmp_path / "home", cwd=CWD_DEBUG, since=LATER) is None
    run = _runner(HERMES_TABLE, (FIX / "hermes-export.jsonl").read_text(encoding="utf-8"))
    assert asrc.read(_spec("hermes"), env={}, home=tmp_path, cwd=CWD_RESEARCH, since=LATER, run=run) is None


def test_an_empty_store_answer_is_a_fallback_not_an_exact(tmp_path):
    cfg = tmp_path / "claude-config"
    d = cfg / "projects" / asrc.cwd_slug(CWD_IMPL)
    d.mkdir(parents=True)
    line = {"type": "assistant", "timestamp": "2026-09-07T10:00:06.000Z",
            "message": {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": "   "}]}}
    (d / f"{SESSION}.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
    assert asrc.read(_spec("claude"), env={"CLAUDE_CONFIG_DIR": str(cfg)}, home=tmp_path, cwd=CWD_IMPL,
                     since=SINCE, session=SESSION) is None


def test_a_corrupt_store_yields_none_without_raising(tmp_path):
    env = _claude_store(tmp_path, CWD_IMPL, src="corrupt.jsonl")
    assert asrc.read(_spec("claude"), env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=SINCE, session=SESSION) is None
    run = _runner("garbage table", "not json {{{")
    assert asrc.read(_spec("hermes"), env={}, home=tmp_path, cwd=CWD_RESEARCH, since=SINCE, run=run) is None
    assert asrc.read(_spec("opencode"), env={}, home=tmp_path, cwd=CWD_REVIEW, since=SINCE, run=run) is None

    def boom(argv, **_kw):
        raise RuntimeError("subprocess exploded")

    assert asrc.read(_spec("hermes"), env={}, home=tmp_path, cwd=CWD_RESEARCH, since=SINCE, run=boom) is None
    assert asrc.read({"kind": "weird"}, env={}, home=tmp_path, cwd=CWD_IMPL, since=SINCE) is None
    assert asrc.read(None, env={}, home=tmp_path, cwd=CWD_IMPL, since=SINCE) is None


def test_agy_has_no_answer_source_and_keeps_the_scrape_confidence():
    """agy 의 저장소는 SQLite 블롭이라 디코딩이 미측정 — 리더가 없고, 없음은 곧 스크랩이다(D106: 지어내지 않는다)."""
    assert asrc.family_of_command("agy") is None and asrc.family_of_command("grok") is None
    assert asrc.spec_for(None, command="agy") is None
    assert asrc.spec_for({"engine": {}}, command="agy") is None


def test_the_manifest_can_pin_or_deny_the_store():
    pinned = {"engine": {"answer_source": {"kind": "codex-rollout", "path": "/x/{session}.jsonl", "token": "newest"}}}
    assert asrc.spec_for(pinned, command="codex")["path"] == "/x/{session}.jsonl"
    denied = {"engine": {"answer_source": None}}
    assert asrc.spec_for(denied, command="codex") is None, "프로브가 null 로 부정한 것은 스크랩이다"
    assert asrc.spec_for({"engine": {"answer_source": {"kind": "made-up"}}}, command="codex") is None


# ── 템플릿·자리표시자 ─────────────────────────────────────────────────
def test_cwd_slug_replaces_separators_with_dashes():
    assert asrc.cwd_slug(r"C:\Users\someone\nabla") == "C--Users-someone-nabla"
    assert asrc.cwd_slug("/home/u/my project") == "-home-u-my-project"


def test_templates_resolve_from_env_first_then_home(tmp_path):
    home = tmp_path / "home"
    (home / ".codex" / "sessions" / "a").mkdir(parents=True)
    (home / ".codex" / "sessions" / "a" / "rollout-1.jsonl").write_text("{}", encoding="utf-8")
    iso = tmp_path / "iso-codex"
    (iso / "sessions" / "b").mkdir(parents=True)
    (iso / "sessions" / "b" / "rollout-2.jsonl").write_text("{}", encoding="utf-8")
    tpl = asrc.DEFAULTS["codex"]["path"]
    from_home = asrc.resolve_path(tpl, env={}, home=home, cwd=CWD_DEBUG, session=None)
    from_env = asrc.resolve_path(tpl, env={"CODEX_HOME": str(iso)}, home=home, cwd=CWD_DEBUG, session=None)
    assert [p.name for p in from_home] == ["rollout-1.jsonl"]
    assert [p.name for p in from_env] == ["rollout-2.jsonl"], "격리 홈(env)이 실홈보다 먼저 — 프로브가 잰 템플릿이 실홈에도 맞는 이유"


# ── PtySession 의 폴백 — 리더가 None 이면 스크랩의 confidence 그대로 (S9 design §5) ───────────────
class _Term:
    def __init__(self, screen):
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


_PROMPT = "What is 7 times 6? Answer with just the number."
_SCREEN = f"\x1b[1;1H❯ {_PROMPT}\r\n\r\n42\r\n"


@pytest.fixture
def pty_screen(monkeypatch):
    from backend.terminal import idle
    from backend.terminal import session as term

    from backend.executor.sessions import PtySession

    monkeypatch.setattr(term, "open_session", lambda argv, **kw: _Term(_SCREEN))

    async def wait_idle(session, **kw):
        return "idle"

    monkeypatch.setattr(idle, "wait_idle", wait_idle)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 0.0)     # 유예는 실 TUI 의 것


def _pty(folder, row, manifest=None):
    import asyncio

    from backend.executor.sessions import PtySession

    sess = PtySession(row, manifest=manifest, api_base=None)
    return asyncio.run(sess.send(_PROMPT, {"id": "n"}, folder))


def test_without_an_answer_source_the_scrape_fallback_keeps_its_own_confidence(pty_screen, tmp_path):
    """agy 는 리더가 없다 — 스크랩의 `high` 가 그대로 confidence 이고 `answer_source` 는 None 이다."""
    row = {"id": "antigravity", "detect": "agy", "launch": ["agy"], "inject": "flag-prompt-interactive"}
    res = _pty(tmp_path, row)
    assert res.ok and res.text == "42" and res.confidence == "high" and res.answer_source is None


def test_a_corrupt_store_falls_back_to_the_scrape_instead_of_failing_the_node(pty_screen, tmp_path):
    """저장소가 깨져 있어도 노드는 죽지 않는다 — 리더가 None 을 내고 스크랩이 받는다."""
    row = {"id": "claude", "detect": "claude", "launch": ["claude"], "inject": "argv"}
    corrupt = str(FIX / "corrupt.jsonl").replace("\\", "/")
    manifest = {"engine": {"answer_source": {"kind": "claude-jsonl", "path": corrupt, "token": "newest"}}}
    res = _pty(tmp_path, row, manifest)
    assert res.ok and res.text == "42" and res.confidence == "high" and res.answer_source is None


# ── iterate 회차 1 — 지적을 잠근다 ───────────────────────────────────────
def test_a_broken_candidate_does_not_hide_the_next_one(tmp_path):
    """후보 다섯 중 첫 export 가 JSON 이 아니어도 둘째를 본다 — 후보 단위로 실패한다."""
    exports = {"20260907_100000_broken": "not json {{{",
               "20260907_100000_abcdef": (FIX / "hermes-export.jsonl").read_text(encoding="utf-8")}
    table = HERMES_TABLE.replace("20260907_100000_abcdef", "20260907_100000_broken", 1) + \
        "## 역할 (Role)                 000_research       3m ago        20260907_100000_abcdef\n"

    def run(argv, **_kw):
        if "list" in argv:
            return table
        return exports.get(argv[argv.index("--session-id") + 1], "")

    ans = asrc.read(_spec("hermes"), env={}, home=tmp_path, cwd=CWD_RESEARCH, since=SINCE, run=run)
    assert ans is not None and ans.session == "20260907_100000_abcdef"


def test_the_token_picks_the_candidate_and_the_kind_reads_it(tmp_path):
    """`argv` 는 띄울 때 준 id 의 파일이 먼저, `newest` 는 시작 시각 이후 최신 — 같은 kind 라도 token 이 고른다."""
    env = _claude_store(tmp_path, CWD_IMPL)
    # 같은 slug 아래 더 새 파일이 있어도 argv 의 id 가 이긴다
    d = tmp_path / "claude-config" / "projects" / asrc.cwd_slug(CWD_IMPL)
    other = {"type": "assistant", "timestamp": "2026-09-07T10:00:09.000Z",
             "message": {"role": "assistant", "stop_reason": "end_turn",
                         "content": [{"type": "text", "text": "other session"}]}}
    newer = d / "99999999-0000-4000-8000-000000000000.jsonl"
    newer.write_text(json.dumps(other) + "\n", encoding="utf-8")
    import os
    import time

    os.utime(newer, (time.time() + 10, time.time() + 10))     # 같은 틱에 쓰인 두 파일은 순서가 안 정해진다 — 못 박는다
    argv_spec = {**_spec("claude"), "token": "argv"}
    assert asrc.read(argv_spec, env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=SINCE, session=SESSION).text == "42"
    newest_spec = {**_spec("claude"), "token": "newest"}
    assert asrc.read(newest_spec, env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=SINCE, session=SESSION).text == "other session"


def test_an_interim_claude_message_before_the_tools_is_not_the_answer(tmp_path):
    """실팀 3회차 — 구현자가 "먼저 읽고 … 하겠습니다" 를 낸 뒤 도구를 부르는 동안 리더가 그것을 답으로 냈다.
    턴의 끝은 `stop_reason == end_turn` 뿐이다."""
    cfg = tmp_path / "claude-config"
    d = cfg / "projects" / asrc.cwd_slug(CWD_IMPL)
    d.mkdir(parents=True)
    lines = [
        {"type": "user", "timestamp": "2026-09-07T10:00:00.000Z", "message": {"role": "user", "content": "do it"}},
        {"type": "assistant", "timestamp": "2026-09-07T10:00:03.000Z",
         "message": {"role": "assistant", "stop_reason": "tool_use",
                     "content": [{"type": "text", "text": "I will read the spec first."}, {"type": "tool_use", "id": "t", "name": "Read", "input": {}}]}},
    ]
    f = d / f"{SESSION}.jsonl"
    f.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    env = {"CLAUDE_CONFIG_DIR": str(cfg)}
    pending = asrc.read(_spec("claude"), env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=SINCE, session=SESSION)
    assert pending is not None and pending.state == asrc.IN_PROGRESS and pending.text == ""
    lines.append({"type": "assistant", "timestamp": "2026-09-07T10:00:30.000Z",
                  "message": {"role": "assistant", "stop_reason": "end_turn",
                              "content": [{"type": "text", "text": "Done: iso_duration.py and tests written."}]}})
    f.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    ans = asrc.read(_spec("claude"), env=env, home=tmp_path / "home", cwd=CWD_IMPL, since=SINCE, session=SESSION)
    assert ans is not None and ans.complete and ans.text.startswith("Done:")


def test_a_vendor_error_turn_is_an_error_not_an_answer(tmp_path):
    """실팀 4회차 — claude 가 로그인 만료를 합성 assistant 메시지("Login expired · Please run /login")로 남겼고
    리더가 그것을 exact 답으로 넘겼다. `isApiErrorMessage` 는 답이 아니라 벤더의 오류다."""
    cfg = tmp_path / "claude-config"
    d = cfg / "projects" / asrc.cwd_slug(CWD_IMPL)
    d.mkdir(parents=True)
    lines = [
        {"type": "user", "timestamp": "2026-09-07T10:00:00.000Z", "message": {"role": "user", "content": "do it"}},
        {"type": "assistant", "timestamp": "2026-09-07T10:00:01.000Z", "error": "authentication_failed", "isApiErrorMessage": True,
         "message": {"model": "<synthetic>", "role": "assistant", "stop_reason": "stop_sequence",
                     "content": [{"type": "text", "text": "Login expired · Please run /login"}]}},
    ]
    (d / f"{SESSION}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    ans = asrc.read(_spec("claude"), env={"CLAUDE_CONFIG_DIR": str(cfg)}, home=tmp_path / "home", cwd=CWD_IMPL,
                    since=SINCE, session=SESSION)
    assert ans is not None and ans.state == asrc.ERROR and "authentication_failed" in ans.error and "Login expired" in ans.error
    assert ans.text == "" and not ans.complete


def test_a_hermes_session_whose_last_message_is_the_user_is_still_in_progress(tmp_path):
    raw = json.loads((FIX / "hermes-export.jsonl").read_text(encoding="utf-8"))
    raw["messages"] = raw["messages"][:1]                   # user 만 — 답은 아직
    run = _runner(HERMES_TABLE, json.dumps(raw) + "\n")
    ans = asrc.read(_spec("hermes"), env={}, home=tmp_path, cwd=CWD_RESEARCH, since=SINCE, run=run)
    assert ans is not None and ans.state == asrc.IN_PROGRESS
