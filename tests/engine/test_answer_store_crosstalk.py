"""저장소 리더는 **이 턴의 표지가 든 프롬프트**의 턴만 읽는다 — 같은 작업 폴더의 남의 세션은 exact 답이 아니다 (V2-E-5, D116).

2차 감사(`v2_store_crosstalk.py`·`v2_store_crosstalk2.py`): 워크스페이스 모드에서 사용자가 같은 레포에서 kimi·codex 를 쓰고
있으면 그 대화가 노드의 exact 답이자 판정이 됐다 — kimi 색인은 workDir 로만, codex 는 cwd 와 mtime 으로 골랐고, 노드 자기
세션이 색인에 있어도 더 최근 세션이 이겼다. 이제 PtySession 이 타이핑 본문 끝에 턴 표지를 붙이고(`with_turn_mark`), 리더는
`nonce` 가 든 프롬프트부터를 이 턴으로 본다. 표지가 맞은 턴이 텍스트 없이 끝나면 스크랩이 아니라 오류다(V2-E-12).
합성 저장소만 쓴다 — 실 CLI·실홈은 안 건드린다.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from backend import answer_source as asrc

N = "0123456789ab"                         # 이 턴의 표지
OTHER = "fedcba987654"                     # 다른 턴(앞 턴)의 표지


def _marked(prompt: str, nonce: str = N) -> str:
    return asrc.with_turn_mark(prompt, nonce)


# ── kimi ──────────────────────────────────────────────────────────────
def _kimi_session(home: Path, name: str, rows: list[dict], *, mtime: float, wd: str = "wd_myrepo_aaaaaaaaaaaa") -> Path:
    d = home / "sessions" / wd / f"session_{name}" / "agents" / "main"
    d.mkdir(parents=True)
    p = d / "wire.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    os.utime(p, (mtime, mtime))
    return d.parent.parent


def _kimi_turn(t_ms: int, prompt: str, text: str | None, reason: str = "completed") -> list[dict]:
    rows = [{"type": "turn.prompt", "input": [{"type": "text", "text": prompt}], "time": t_ms}]
    if text:
        rows.append({"type": "context.append_loop_event", "event": {
            "type": "content.part", "step": 1, "part": {"type": "text", "text": text}}})
    rows.append({"type": "turn.ended", "reason": reason})
    return rows


def _index(home: Path, ws: Path, *sessions: Path) -> None:
    (home / "session_index.jsonl").write_text(
        "\n".join(json.dumps({"workDir": str(ws), "sessionDir": str(s)}) for s in sessions) + "\n", encoding="utf-8")


def _read_kimi(home: Path, ws: Path, since: float, nonce: str | None = N):
    return asrc.read(asrc.spec_for(None, command="kimi"), env={"KIMI_CODE_HOME": str(home)},
                     home=home.parent / "home", cwd=ws, since=since, nonce=nonce)


def test_the_user_s_concurrent_kimi_conversation_is_not_this_node_s_answer(tmp_path):
    """`v2_store_crosstalk.py` 의 kimi 갈래 — 색인에는 사용자가 방금 답을 받은 대화뿐이고 이 노드의 세션은 아직 없다."""
    ws = tmp_path / "ws" / "myrepo"
    ws.mkdir(parents=True)
    home = tmp_path / "kimi"
    since = time.time()
    t = int(since * 1000) + 500
    user = _kimi_session(home, "user", _kimi_turn(t, "user's own question", "USER'S OWN CONVERSATION ANSWER"),
                         mtime=since + 1)
    _index(home, ws, user)
    assert _read_kimi(home, ws, since) is None, "남의 대화가 exact 답이 됐다"
    # 표지 없는 읽기(프로브의 measure)는 종전 규칙 그대로 — 이 차이가 곧 수정의 범위다
    legacy = _read_kimi(home, ws, since, nonce=None)
    assert legacy is not None and legacy.text == "USER'S OWN CONVERSATION ANSWER"


def test_this_node_s_indexed_session_wins_over_a_newer_one_without_the_mark(tmp_path):
    """`v2_store_crosstalk2.py` — 둘 다 색인에 있고 사용자의 대화가 더 최근이어도 표지가 든 이 노드의 세션을 읽는다."""
    ws = tmp_path / "ws" / "myrepo"
    ws.mkdir(parents=True)
    home = tmp_path / "kimi"
    since = time.time()
    t = int(since * 1000) + 300
    node = _kimi_session(home, "node", _kimi_turn(t, _marked("verify the plan"), "NODE'S OWN ANSWER"), mtime=since + 1)
    user = _kimi_session(home, "user", _kimi_turn(t, "unrelated", "USER'S CONCURRENT CONVERSATION"), mtime=since + 3)
    _index(home, ws, node, user)
    ans = _read_kimi(home, ws, since)
    assert ans is not None and ans.complete and ans.text == "NODE'S OWN ANSWER" and ans.confidence == "exact"


def test_an_unindexed_node_session_is_found_next_to_an_indexed_user_session(tmp_path):
    """색인이 늦는 동안(kimi 가 늦게 적는다) 색인의 남의 세션에 막히지 않고 이 폴더의 글롭에서 이 노드의 세션을 찾는다."""
    ws = tmp_path / "ws" / "myrepo"
    ws.mkdir(parents=True)
    home = tmp_path / "kimi"
    since = time.time()
    t = int(since * 1000) + 300
    user = _kimi_session(home, "user", _kimi_turn(t, "unrelated", "USER"), mtime=since + 3)
    _kimi_session(home, "node", _kimi_turn(t, _marked("q"), "NODE"), mtime=since + 1)
    _index(home, ws, user)
    ans = _read_kimi(home, ws, since)
    assert ans is not None and ans.text == "NODE"


def test_an_empty_completion_of_this_turn_is_an_error_not_a_scrape(tmp_path):
    """V2-E-12 — 표지가 맞은 턴이 텍스트 없이 `completed` 로 닫혔다. 예전엔 None → 스크랩으로 떨어져 화면의
    "Error: model returned an empty response" 가 ok 답이 됐다."""
    ws = tmp_path / "ws" / "myrepo"
    ws.mkdir(parents=True)
    home = tmp_path / "kimi"
    since = time.time()
    _kimi_session(home, "node", _kimi_turn(int(since * 1000) + 300, _marked("q"), None), mtime=since + 1)
    ans = _read_kimi(home, ws, since)
    assert ans is not None and ans.state == asrc.ERROR and ans.error == asrc.EMPTY_TURN and not ans.complete
    assert _read_kimi(home, ws, since, nonce=None) is None, "표지 없는 읽기는 종전대로 폴백(None)"


def test_the_next_turn_does_not_hide_this_turn_s_answer(tmp_path):
    """같은 TUI 에서 다음 턴이 이미 시작됐어도 이 턴(표지)의 답은 이 턴의 것이다 — 마지막 프롬프트가 아니라 표지가 기준."""
    ws = tmp_path / "ws" / "myrepo"
    ws.mkdir(parents=True)
    home = tmp_path / "kimi"
    since = time.time()
    t = int(since * 1000) + 300
    rows = _kimi_turn(t, _marked("first"), "FIRST ANSWER") + [{"type": "turn.prompt", "input": [
        {"type": "text", "text": _marked("second", OTHER)}], "time": t + 5000}]
    _kimi_session(home, "node", rows, mtime=since + 1)
    ans = _read_kimi(home, ws, since)
    assert ans is not None and ans.complete and ans.text == "FIRST ANSWER"
    nxt = _read_kimi(home, ws, since, nonce=OTHER)
    assert nxt is not None and nxt.state == asrc.IN_PROGRESS


# ── codex ─────────────────────────────────────────────────────────────
def _ts(dt: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() + dt)) + ".000Z"


def _rollout(root: Path, name: str, ws: Path, prompt: str, answer: str, *, prompt_first: bool, mtime: float) -> Path:
    """옛 형식(프롬프트가 task_started 앞, 0.153)과 새 형식(뒤, 0.155) 둘 다 — 이 기계의 두 판에서 잰 순서."""
    user = {"type": "response_item", "timestamp": _ts(1), "payload": {
        "type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}}
    started = {"type": "event_msg", "timestamp": _ts(1), "payload": {"type": "task_started"}}
    rows = [{"type": "session_meta", "timestamp": _ts(1), "payload": {"id": name, "cwd": str(ws)}},
            *([user, started] if prompt_first else [started, user]),
            {"type": "response_item", "timestamp": _ts(2), "payload": {
                "type": "message", "role": "assistant", "content": [{"type": "output_text", "text": answer}]}},
            {"type": "event_msg", "timestamp": _ts(2), "payload": {"type": "task_complete"}}]
    d = root / "sessions" / "2026" / "09" / "25"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"rollout-{name}.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    os.utime(p, (mtime, mtime))
    return p


@pytest.mark.parametrize("prompt_first", [True, False], ids=["old-order", "new-order"])
def test_the_user_s_newer_codex_rollout_in_the_same_cwd_is_skipped(tmp_path, prompt_first):
    """`v2_store_crosstalk.py` 의 codex 갈래 — 같은 cwd 의 rollout 둘, 사용자의 대화가 더 최근이다."""
    ws = tmp_path / "ws" / "myrepo"
    ws.mkdir(parents=True)
    root = tmp_path / "codex"
    since = time.time()
    _rollout(root, "node", ws, _marked("run the tests"), "NODE ANSWER", prompt_first=prompt_first, mtime=since + 1)
    _rollout(root, "user", ws, "user's question", "USER'S CODEX ANSWER", prompt_first=prompt_first, mtime=since + 5)
    spec = asrc.spec_for(None, command="codex")
    ans = asrc.read(spec, env={"CODEX_HOME": str(root)}, home=tmp_path / "home", cwd=ws, since=since, nonce=N)
    assert ans is not None and ans.complete and ans.text == "NODE ANSWER"
    legacy = asrc.read(spec, env={"CODEX_HOME": str(root)}, home=tmp_path / "home", cwd=ws, since=since)
    assert legacy is not None and legacy.text == "USER'S CODEX ANSWER", "표지 없는 읽기는 종전(최신) 규칙"


def test_a_codex_rollout_without_this_turn_s_mark_is_no_answer(tmp_path):
    ws = tmp_path / "ws" / "myrepo"
    ws.mkdir(parents=True)
    root = tmp_path / "codex"
    since = time.time()
    _rollout(root, "user", ws, "user's question", "USER'S CODEX ANSWER", prompt_first=False, mtime=since + 1)
    spec = asrc.spec_for(None, command="codex")
    assert asrc.read(spec, env={"CODEX_HOME": str(root)}, home=tmp_path / "home", cwd=ws, since=since, nonce=N) is None


# ── claude ────────────────────────────────────────────────────────────
def test_claude_newest_fallback_skips_a_newer_session_without_the_mark(tmp_path):
    """`--session-id` 파일이 아직 없을 때의 최신 폴백 — 같은 slug 아래 더 새 파일(사용자의 대화)이 있어도 표지로 가린다."""
    ws = tmp_path / "ws" / "myrepo"
    ws.mkdir(parents=True)
    cfg = tmp_path / "claude-config"
    d = cfg / "projects" / asrc.cwd_slug(ws)
    d.mkdir(parents=True)
    since = time.time()

    def session(name: str, prompt: str, answer: str, mtime: float) -> None:
        rows = [{"type": "user", "timestamp": _ts(1), "message": {"role": "user", "content": prompt}},
                {"type": "assistant", "timestamp": _ts(2), "message": {
                    "role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": answer}]}}]
        p = d / f"{name}.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        os.utime(p, (mtime, mtime))

    session("11111111-0000-4000-8000-000000000001", _marked("q"), "NODE", since + 1)
    session("22222222-0000-4000-8000-000000000002", "user's own", "USER", since + 5)
    spec = asrc.spec_for(None, command="claude")
    ans = asrc.read(spec, env={"CLAUDE_CONFIG_DIR": str(cfg)}, home=tmp_path / "home", cwd=ws, since=since,
                    session="not-written-yet", nonce=N)
    assert ans is not None and ans.text == "NODE"


@pytest.mark.parametrize("array_content", [False, True], ids=["string-content", "text-blocks"])
def test_claude_stop_hook_continuation_replaces_the_pre_feedback_final(tmp_path, array_content):
    path = tmp_path / "claude.jsonl"
    rows = [
        {"type": "user", "message": {"content": _marked("check the result")}},
        {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
            {"type": "text", "text": "stale final"}]}},
    ]

    def read():
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        return asrc._read_claude_jsonl(path, since=0, nonce=N)

    assert read() == (asrc.COMPLETE, "stale final")
    content = "Stop hook feedback: inspect the calculation again"
    rows.append({"type": "user", "isMeta": True, "message": {
        "content": [{"type": "text", "text": content}] if array_content else content}})
    assert read() == (asrc.IN_PROGRESS, ""), "이음이 기록됐으면 직전 완료 답을 반환하면 안 된다"
    rows.extend([
        {"type": "attachment", "attachment": {"type": "hook_blocking_error"}},
        {"type": "system", "subtype": "stop_hook_summary"},
    ])
    assert read() == (asrc.IN_PROGRESS, "")
    rows.extend([
        {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
            {"type": "text", "text": "feedback processed"}]}},
        {"type": "system", "subtype": "stop_hook_summary"},
    ])
    assert read() == (asrc.COMPLETE, "feedback processed")


@pytest.mark.parametrize("row,expected", [
    ({"type": "attachment", "attachment": {"type": "hook_blocking_error"}}, (asrc.IN_PROGRESS, "")),
    ({"type": "system", "subtype": "stop_hook_summary"}, (asrc.COMPLETE, "original")),
    ({"type": "attachment", "attachment": "malformed"}, (asrc.COMPLETE, "original")),
])
def test_claude_blocking_attachment_invalidates_completion_but_summary_does_not(tmp_path, row, expected):
    path = tmp_path / "claude.jsonl"
    rows = [
        {"type": "user", "message": {"content": _marked("q")}},
        {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
            {"type": "text", "text": "original"}]}}, row,
    ]
    path.write_text("\n".join(json.dumps(item) for item in rows), encoding="utf-8")
    assert asrc._read_claude_jsonl(path, since=0, nonce=N) == expected


@pytest.mark.parametrize("meta,content", [(False, "Stop hook feedback: a real next prompt"), (True, "unrelated metadata")])
def test_claude_hook_exception_does_not_merge_an_unrelated_next_turn(tmp_path, meta, content):
    path = tmp_path / "claude.jsonl"
    rows = [
        {"type": "user", "message": {"content": _marked("first")}},
        {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
            {"type": "text", "text": "FIRST ANSWER"}]}},
        {"type": "user", "isMeta": meta, "message": {"content": content}},
        {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
            {"type": "text", "text": "OTHER ANSWER"}]}},
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    assert asrc._read_claude_jsonl(path, since=0, nonce=N) == (asrc.COMPLETE, "FIRST ANSWER")


# ── 명령 kind(hermes·opencode) ──────────────────────────────────────────
def test_hermes_and_opencode_exports_are_matched_by_the_mark(tmp_path):
    ws = Path(r"C:\Users\Public\nabla-exec\run1\000_research")
    since = time.time()
    hermes = {"id": "20260925_1", "cwd": str(ws), "started_at": since - 3600, "messages": [
        {"role": "user", "content": _marked("earlier turn", OTHER)}, {"role": "assistant", "content": "OLD"},
        {"role": "user", "content": _marked("this turn")}, {"role": "assistant", "content": "NEW"}]}
    table = "Title  Workspace  Last Active  ID\n" + "q  000_research  now  20260925_1\n"

    def run(argv, **_kw):
        return table if "list" in argv else json.dumps(hermes) + "\n"

    ans = asrc.read(asrc.spec_for(None, command="hermes"), env={}, home=tmp_path, cwd=ws, since=since, run=run, nonce=N)
    assert ans is not None and ans.text == "NEW", "이어 쓰는 TUI 세션(시작은 옛날)도 표지로 이 턴을 고른다"
    foreign = asrc.read(asrc.spec_for(None, command="hermes"), env={}, home=tmp_path, cwd=ws, since=since, run=run,
                        nonce="aaaaaaaaaaaa")
    assert foreign is None

    oc = {"info": {"id": "ses_x", "directory": str(ws), "time": {"updated": (since + 5) * 1000}}, "messages": [
        {"info": {"role": "user"}, "parts": [{"type": "text", "text": _marked("q")}]},
        {"info": {"role": "assistant"}, "parts": [{"type": "text", "text": "OK"}, {"type": "step-finish"}]}]}

    def run_oc(argv, **_kw):
        return "ses_x  title  now\n" if "list" in argv else json.dumps(oc)

    ans2 = asrc.read(asrc.spec_for(None, command="opencode"), env={}, home=tmp_path, cwd=ws, since=since, run=run_oc,
                     nonce=N)
    assert ans2 is not None and ans2.text == "OK"
    assert asrc.read(asrc.spec_for(None, command="opencode"), env={}, home=tmp_path, cwd=ws, since=since, run=run_oc,
                     nonce="aaaaaaaaaaaa") is None


# ── 표지 모양 ───────────────────────────────────────────────────────────
def test_the_mark_keeps_a_one_line_prompt_on_one_line_and_is_stripped_from_answers():
    one = asrc.with_turn_mark("hi", N)
    assert "\n" not in one and one.endswith(asrc.turn_mark(N)), "한 줄이 여러 줄이 되면 타이핑이 bracketed paste 로 바뀐다"
    many = asrc.with_turn_mark("a\nb", N)
    assert many.splitlines()[-1] == asrc.turn_mark(N)
    assert asrc.TURN_MARK_RE.fullmatch(asrc.turn_mark(asrc.new_turn_nonce()))
    assert asrc.strip_turn_marks(f"answer\n{asrc.turn_mark(N)}") == "answer"
