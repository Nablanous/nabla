"""터미널 단계의 조각 판독기(D790) — CLI 세션 기록의 새 줄을 headless 와 같은 진행 조각으로 옮긴다. 합성 기록만 쓴다(실 CLI · 실홈 없음).

기록의 꼴은 `fixtures/answer_source/` 의 실측(2026-09-07)과 각 CLI 의 공개 정의를 따른다. 잠그는 계약은 셋이다: 이 턴의 표지 뒤만 읽는다,
새 줄만 한 번씩 낸다, 모르는 줄 · 깨진 줄에서 예외가 없다.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend import answer_source as store
from backend.executor.sessions import PtySession
from backend.executor.turn_steps import TurnSteps
from tests.engine.test_transport_pty import CLAUDE_ROW, PROMPT, _FakeTerm, fake_terminal  # noqa: F401 — 픽스처를 함께 쓴다

N = "0123456789ab"


def _said(text: str) -> str:
    return store.with_turn_mark(text, N)


def _write(path: Path, rows: list, *, tail: str = "") -> Path:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows) + tail, encoding="utf-8")
    return path


def _read(steps: TurnSteps) -> list[dict]:
    steps.read()
    return steps.drain()


def _following(kind: str, path: Path | None = None, raw: str | None = None) -> TurnSteps:
    steps = TurnSteps(N)
    steps.follow(store.Answer(text="", kind=kind, path=str(path) if path else "export", state=store.IN_PROGRESS, raw=raw))
    return steps


def _short(events: list[dict], *keys: str) -> list[tuple]:
    return [tuple(event.get(key) for key in keys) for event in events]


# ── claude ──
def _claude(*blocks, kind="assistant", **extra) -> dict:
    return {"type": kind, "message": {"role": kind, "content": list(blocks)}, **extra}


CLAUDE = [
    {"type": "user", "message": {"content": "someone else's question"}},
    _claude({"type": "text", "text": "not this turn"}),
    {"type": "user", "message": {"content": _said("Count the files")}},
    _claude({"type": "thinking", "thinking": "A listing is enough."}),
    _claude({"type": "text", "text": "Listing the folder."}),
    _claude({"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {"command": "ls", "description": "List files"}}),
    _claude({"type": "tool_use", "id": "sub", "name": "Read", "input": {"file_path": "x"}}, isSidechain=True),
    _claude({"type": "tool_result", "tool_use_id": "tu_1", "content": "a.py\nb.py"}, kind="user"),
]


def test_a_claude_session_becomes_the_same_pieces_as_a_headless_step(tmp_path):
    steps = _following("claude-jsonl", _write(tmp_path / "s.jsonl", CLAUDE))
    events = _read(steps)
    assert _short(events, "kind", "text", "tool", "target", "call_id") == [
        ("think", "A listing is enough.", None, None, None),
        ("say", "Listing the folder.\n\n", None, None, None),
        ("tool", None, "Bash", "ls", "tu_1"),
        ("result", "a.py\nb.py", None, None, "tu_1"),
    ], "다른 턴의 글이나 하위 에이전트의 일은 이 단계의 것이 아니다"
    assert events[2]["desc"] == "List files" and events[2]["audit_actions"], "감사 칸도 headless 와 같다"
    assert events[3]["ok"] is True and events[3]["lines"] == 2


def test_only_finished_new_lines_are_read(tmp_path):
    path = tmp_path / "s.jsonl"
    last = json.dumps(_claude({"type": "text", "text": "2 files"}))
    steps = _following("claude-jsonl", _write(path, CLAUDE, tail=last[:20]))
    assert len(_read(steps)) == 4
    assert _read(steps) == [], "같은 줄을 두 번 내지 않는다"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(last[20:] + "\n")
    assert _short(_read(steps), "kind", "text") == [("say", "2 files\n\n")], "쓰이던 줄은 다 쓰인 뒤에 온다"


def test_the_turn_mark_never_reaches_the_reader(tmp_path):
    rows = [CLAUDE[2], _claude({"type": "text", "text": f"You wrote {store.turn_mark(N)} here"})]
    [event] = _read(_following("claude-jsonl", _write(tmp_path / "s.jsonl", rows)))
    assert "nabla turn" not in event["text"]


# ── codex ──
def _item(**payload) -> dict:
    return {"type": "response_item", "payload": payload}


def test_a_codex_rollout_shows_commands_patches_and_the_plan(tmp_path):
    patch = "*** Begin Patch\n*** Update File: app.py\n@@\n-old\n+new\n+more\n*** End Patch"
    rows = [
        {"type": "session_meta", "payload": {"id": "x"}},
        _item(type="message", role="user", content=[{"type": "input_text", "text": _said("Fix it")}]),
        _item(type="reasoning", summary=[{"type": "summary_text", "text": "Planning"}], encrypted_content="…"),
        _item(type="function_call", name="update_plan", call_id="c0",
              arguments=json.dumps({"plan": [{"step": "Read", "status": "completed"}, {"step": "Fix", "status": "in_progress"}]})),
        _item(type="function_call_output", call_id="c0", output="Plan updated"),
        _item(type="function_call", name="shell", call_id="c1", arguments=json.dumps({"command": ["bash", "-lc", "pytest -q"]})),
        _item(type="function_call_output", call_id="c1", output="Exit code: 1\nWall time: 0.2 seconds\nOutput:\n1 failed\n"),
        _item(type="function_call", name="write_stdin", call_id="c2", arguments='{"chars": ""}'),
        _item(type="function_call_output", call_id="c2", output="still running"),
        _item(type="custom_tool_call", name="apply_patch", call_id="c3", input=patch),
        _item(type="custom_tool_call_output", call_id="c3", output=json.dumps({"output": "Done", "metadata": {"exit_code": 0}})),
        _item(type="web_search_call", id="w1", action={"type": "search", "query": "pytest flags"}),
        {"type": "event_msg", "payload": {"type": "agent_message", "message": "Fixed."}},
        _item(type="message", role="assistant", content=[{"type": "output_text", "text": "Fixed."}]),
    ]
    events = _read(_following("codex-rollout", _write(tmp_path / "rollout-1.jsonl", rows)))
    assert _short(events, "kind", "tool", "target", "call_id") == [
        ("think", None, None, None),
        ("tool", "update_plan", "", "c0"), ("result", None, None, "c0"),
        ("tool", "shell", "pytest -q", "c1"), ("result", None, None, "c1"),
        ("write", "apply_patch", "app.py", "c3"), ("result", None, None, "c3"),
        ("tool", "web_search", "pytest flags", "w1"),
        ("say", None, None, None),
    ], "명령을 기다리기만 하는 호출과 되풀이된 알림은 줄이 아니다"
    assert events[2]["text"] == "✔ Read\n□ Fix"
    assert (events[4]["ok"], events[4]["exit_code"], events[4]["text"]) == (False, 1, "1 failed")
    assert (events[5]["added"], events[5]["removed"]) == (2, 1)
    assert (events[6]["ok"], events[6]["text"]) == (True, "Done")


# ── kimi ──
def _loop(**event) -> dict:
    return {"type": "context.append_loop_event", "event": event}


def test_kimi_pieces_of_one_step_join_into_one_block(tmp_path):
    rows = [
        {"type": "turn.prompt", "input": [{"type": "text", "text": _said("Go")}]},
        _loop(type="content.part", stepUuid="s1", part={"type": "think", "think": "Look first."}),
        _loop(type="tool.call", stepUuid="s1", toolCallId="t1", name="Read", args={"path": "a.md"}),
        _loop(type="tool.result", toolCallId="t1", result={"output": "# A"}),
        _loop(type="content.part", stepUuid="s2", part={"type": "text", "text": "O"}),
        _loop(type="content.part", stepUuid="s2", part={"type": "text", "text": "K"}),
        {"type": "turn.ended", "reason": "completed"},
    ]
    events = _read(_following("kimi-wire", _write(tmp_path / "wire.jsonl", rows)))
    assert _short(events, "kind", "text", "tool", "block_id", "text_mode") == [
        ("think", "Look first.", None, "s1:think", "append"),
        ("tool", None, "Read", None, None),
        ("result", "# A", None, None, None),
        ("say", "O", None, "s2:text", "append"), ("say", "K", None, "s2:text", "append"),
    ]


# ── export 를 쓰는 CLI ──
def test_a_hermes_export_is_read_again_without_repeating(tmp_path):
    messages = [
        {"id": 1, "role": "user", "content": _said("Look it up")},
        {"id": 2, "role": "assistant", "content": "", "tool_calls": [{"id": "h1", "function": {"name": "terminal", "arguments": '{"command": "date"}'}}]},
        {"id": 3, "role": "tool", "tool_call_id": "h1", "content": "Tue"},
    ]
    steps = _following("hermes-export", raw=json.dumps({"messages": messages}))
    assert _short(_read(steps), "kind", "tool", "target", "text") == [("tool", "terminal", "date", None), ("result", None, None, "Tue")]
    messages.append({"id": 4, "role": "assistant", "content": "It is Tuesday."})
    steps.follow(store.Answer(text="", kind="hermes-export", path="export", raw=json.dumps({"messages": messages})))
    assert _short(_read(steps), "kind", "text") == [("say", "It is Tuesday.\n\n")]


def test_an_opencode_part_that_grew_replaces_its_own_block():
    def export(text: str, status: str) -> str:
        return "Exporting session: ses_1\n" + json.dumps({"messages": [
            {"info": {"role": "user"}, "parts": [{"type": "text", "text": _said("Read it")}]},
            {"info": {"role": "assistant"}, "parts": [
                {"id": "p1", "type": "tool", "tool": "read", "callID": "o1", "state": {"status": status, "input": {"filePath": "a.md"}, "output": "# A"}},
                {"id": "p2", "type": "text", "text": text}]}]})

    steps = _following("opencode-export", raw=export("Rea", "running"))
    assert _short(_read(steps), "kind", "target", "text") == [("tool", "a.md", None), ("say", None, "Rea\n\n")]
    steps.follow(store.Answer(text="", kind="opencode-export", path="export", raw=export("Reading it", "completed")))
    grown = _read(steps)
    assert _short(grown, "kind", "text", "block_id", "text_mode") == [("result", "# A", None, None), ("say", "Reading it\n\n", "p2", "replace")]


def test_an_opencode_2_session_becomes_the_same_pieces():
    """2.x 의 꼴(`type` 과 `content`, 2.6.7 실측)도 같은 조각이다. 쓰다 만 인자는 부르지 않은 도구이고, 실패한 도구는 까닭을 남긴다."""
    raw = (Path(__file__).parent / "fixtures" / "answer_source" / "opencode-2-export.json").read_text(encoding="utf-8")

    def upto(state: dict) -> str:
        doc = json.loads(raw)
        doc["messages"] = doc["messages"][:2]
        doc["messages"][1]["content"][1]["state"] = state
        return json.dumps(doc)

    steps = _following("opencode-export", raw=upto({"status": "streaming", "input": '{"comm'}))
    assert _short(_read(steps), "kind", "text") == [("say", "Asking the shell.\n\n")]
    steps.follow(store.Answer(text="", kind="opencode-export", path="export", raw=raw))
    assert _short(_read(steps), "kind", "tool", "target", "text", "ok") == [
        ("tool", "shell", "echo hi", None, None), ("result", None, None, "hi", True), ("say", None, None, "The shell said hi.\n\n", None)]
    broken = {"status": "error", "input": {"command": "nope"}, "error": {"type": "unknown", "message": "Command not found: nope"}}
    assert _short(_read(_following("opencode-export", raw=upto(broken))), "kind", "text", "ok")[-1] == ("result", "Command not found: nope", False)


@pytest.mark.parametrize("kind", ["claude-jsonl", "codex-rollout", "kimi-wire"])
def test_unknown_and_broken_lines_are_silent(tmp_path, kind):
    opened = {"claude-jsonl": CLAUDE[2], "codex-rollout": _item(type="message", role="user", content=_said("q")),
              "kimi-wire": {"type": "turn.prompt", "input": _said("q")}}[kind]
    path = tmp_path / "s.jsonl"
    path.write_text(json.dumps(opened) + '\n{"half": \n[1, 2]\n"text"\n{"type": 42, "message": "x", "payload": 3, "event": []}\n'
                    '{"type": "assistant", "message": null}\n{"type": "response_item", "payload": {"type": "function_call", "arguments": 7}}\n', encoding="utf-8")
    assert [e for e in _read(_following(kind, path)) if e.get("tool") != "?"] == []
    assert _read(_following(kind, tmp_path / "gone.jsonl")) == []


# ── 터미널 세션 ──
def test_a_terminal_step_streams_its_work_before_the_answer_returns(tmp_path, fake_terminal, monkeypatch):  # noqa: F811
    """기록이 자라는 동안 조각이 차례로 나오고, 마지막 글까지 다 나온 뒤에 답이 돌아온다. 표시 콜백의 예외는 실행을 죽이지 않는다."""
    path = tmp_path / "s.jsonl"
    reads = {"n": 0}

    def read(spec, *, nonce, **kw):
        reads["n"] += 1
        rows = [{"type": "user", "message": {"content": store.with_turn_mark(PROMPT, nonce)}}, *CLAUDE[3:]]
        done = reads["n"] == 2
        _write(path, rows + ([_claude({"type": "text", "text": "2 files"})] if done else []))
        return store.Answer(text="2 files" if done else "", kind="claude-jsonl", path=str(path),
                            state=store.COMPLETE if done else store.IN_PROGRESS)

    monkeypatch.setattr(store, "read", read)
    monkeypatch.setattr(PtySession, "READER_RETRY_S", 0.01)
    got: list[dict] = []

    def on_output(event):
        got.append(event)
        if event["kind"] == "think":
            raise RuntimeError("a display bug")

    res = asyncio.run(PtySession(CLAUDE_ROW).send(PROMPT, {"id": "n"}, tmp_path, on_output=on_output))
    assert res.ok and res.text == "2 files"
    assert _short(got, "kind", "node") == [("think", "n"), ("say", "n"), ("tool", "n"), ("result", "n"), ("say", "n")]
    assert got[-1]["text"] == "2 files\n\n"
