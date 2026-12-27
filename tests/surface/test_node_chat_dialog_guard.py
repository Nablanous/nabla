"""노드 대화의 typed 갈래도 대화상자 화면에는 치지 않는다 — V2-E-13 의 서버 몫(가짜 터미널, 실 TUI 는 안 띄운다).

러너의 `PtySession.send` 는 V2-E-13 에서 화면이 승인·신뢰 대화상자면 한 글자도 안 치게 됐다. 노드 대화는 도는 run 의 pane 에
**직접** 타이핑하는 두 번째 자리라 같은 가드가 없으면, 사람이 보낸 질문과 Enter 가 대화상자의 기본값("Yes, proceed")을 확정해
사람에게 남긴 결정을 넘긴다. 가드는 `inject.type_prompt(refuse=)` 와 러너의 화면 검사(`sessions._dialog_on_screen`) 그대로다.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from backend import node_chat
from backend.executor.adapters.base import DIALOG_ERROR

DIALOG = ("\x1b[1;1H> You are in C:\\x\\node\r\n  Do you trust the contents of this directory?\r\n"
          "› 1. Yes, continue\r\n  2. No, quit\r\n  Press enter to continue\r\n")
ANSWERED = "\x1b[1;1H❯ q\r\n\r\n42\r\n"


class _Term:
    def __init__(self, screen: str):
        self.id = "t1"
        self.screen = screen
        self.cols, self.rows = 120, 32
        self.alive = True
        self.typed = ""

    def buffer(self):
        return self.screen

    def write(self, data):
        self.typed += data


def _chat(tmp_path, term):
    run = {"run_id": "r1", "run_dir": str(tmp_path), "status": "running", "node_executions": [],
           "structure": {"graph": {"nodes": [{"id": "a", "model": {"id": "m"}, "transport": "pty"}]}}}
    live = SimpleNamespace(node_id="a", capabilities={"pty": True, "resume": True}, session=term, resume_token="uuid-1")
    handle = SimpleNamespace(done=asyncio.Event(),
                             runner=SimpleNamespace(pty_session_for=lambda nid: live, node_states={"a": {"state": "running"}}))
    return asyncio.run(node_chat.chat("r1", "a", "go ahead", manager=SimpleNamespace(handles={"r1": handle}),
                                      done=False, run=run))


def _chat_events(tmp_path):
    lines = (tmp_path / "events.ndjson").read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines if x.strip()]


@pytest.mark.parametrize("screen", [DIALOG, "\x1b[1;1HHooks need review\r\n  Trust all and continue\r\n"
                                           "  Continue without trusting\r\nenter confirm · esc skip\r\n"],
                         ids=["folder-trust", "codex-hook-review"])
def test_a_dialog_on_the_pane_is_not_typed_into(tmp_path, screen):
    term = _Term(screen)
    res = _chat(tmp_path, term)
    assert term.typed == "", "대화상자 화면에 질문과 Enter 를 쳤다 — 사람에게 남긴 결정을 넘긴다"
    assert res["mode"] == "typed" and res["ok"] is False and res["error"].startswith(DIALOG_ERROR)
    assert res["session_token"] is None                  # 실패한 턴의 토큰은 안 싣는다
    ev = _chat_events(tmp_path)[-1]
    assert ev["event"] == "node_chat" and ev["ok"] is False and ev["error"].startswith(DIALOG_ERROR)


def test_a_normal_screen_is_still_typed_into(tmp_path):
    term = _Term(ANSWERED)
    res = _chat(tmp_path, term)
    assert "go ahead" in term.typed and "Untrusted feedback" in term.typed and term.typed.endswith("\r")
    assert res["mode"] == "typed" and res["ok"] is True and res["session_token"] == "uuid-1"
